"""finops-remediator live re-check (Step 3.5a, pytest + moto; metrics are stubbed)."""
import datetime as dt

import boto3
import pytest
from botocore.exceptions import ClientError

from finops_common import constants as c
from finops_common.settings import load_settings
from remediator import recheck as rc

SG = "ap-southeast-1"
ACCOUNT = "123456789012"


def settings(**env):
    return load_settings({"AWS_REGION": SG, "PROFILE": "TEST", **env})


def later():
    """Far enough after moto's launch time for the TEST 1 h window."""
    return dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=2)


def tagspec(rtype, tags):
    return [{"ResourceType": rtype, "Tags": [{"Key": k, "Value": v} for k, v in tags.items()]}] if tags else []


def volume(tags=None):
    ec2 = boto3.client("ec2", region_name=SG)
    return ec2.create_volume(AvailabilityZone=f"{SG}a", Size=1, VolumeType="gp3",
                             TagSpecifications=tagspec("volume", tags))["VolumeId"]


def instance(tags=None):
    ec2 = boto3.client("ec2", region_name=SG)
    kw = {"ImageId": "ami-12c6146b", "MinCount": 1, "MaxCount": 1, "InstanceType": "t3.micro"}
    if tags:
        kw["TagSpecifications"] = tagspec("instance", tags)
    return ec2.run_instances(**kw)["Instances"][0]["InstanceId"]


def rec(waste, arn, rtype, **extra):
    return {"resource_arn": arn, "waste_type": waste, "resource_type": rtype, "region": SG, **extra}


def vol_rec(vol_id, waste=c.WASTE_EBS_UNATTACHED):
    return rec(waste, f"arn:aws:ec2:{SG}:{ACCOUNT}:volume/{vol_id}", c.RESOURCE_EBS_VOLUME)


def inst_rec(inst_id, waste=c.WASTE_EC2_IDLE):
    return rec(waste, f"arn:aws:ec2:{SG}:{ACCOUNT}:instance/{inst_id}", c.RESOURCE_EC2_INSTANCE)


@pytest.fixture
def metrics(monkeypatch):
    """Stub GetMetricData: set metrics.values = {"cpu": [...], "conn": [...]}."""
    class Stub:
        values = {}
        calls = []

        def __call__(self, cw, queries, start, end):
            self.calls.append((start, end, queries))
            return {q["Id"]: list(self.values.get(q["Id"], [])) for q in queries}
    stub = Stub()
    monkeypatch.setattr(rc, "_metric_values", stub)
    return stub


# ----------------------------------------------------------------- EBS ----

def test_ebs_available_is_match_with_tags(aws):
    v = volume({"finops-test": "true"})
    r = rc.recheck(vol_rec(v), settings(), later())
    assert r.result == c.MATCH and r.test_tagged and r.facts["state"] == "available"


def test_ebs_attached_is_clear(aws):
    """M3: attaching a volume after its approval request ends RESOLVED, no delete."""
    v, i = volume(), instance()
    boto3.client("ec2", region_name=SG).attach_volume(VolumeId=v, InstanceId=i, Device="/dev/sdf")
    r = rc.recheck(vol_rec(v), settings(), later())
    assert r.result == c.CLEAR and "in-use" in r.reason


def test_ebs_deleted_is_clear(aws):
    v = volume()
    boto3.client("ec2", region_name=SG).delete_volume(VolumeId=v)
    assert rc.recheck(vol_rec(v), settings(), later()).result == c.CLEAR


def test_now_excluded_is_unknown(aws):
    v = volume({"finops-exclude": "true"})
    r = rc.recheck(vol_rec(v), settings(), later())
    assert r.result == c.UNKNOWN and "finops-exclude" in r.reason


def test_aws_error_is_unknown(aws, monkeypatch):
    def throttled(*_a, **_k):
        raise ClientError({"Error": {"Code": "Throttling", "Message": "slow down"}}, "DescribeVolumes")

    class FakeEc2:
        describe_volumes = staticmethod(throttled)

    monkeypatch.setattr(rc, "client", lambda *_a, **_k: FakeEc2())
    r = rc.recheck(vol_rec("vol-0abc"), settings(), later())
    assert r.result == c.UNKNOWN and "Throttling" in r.reason


# ----------------------------------------------------------------- EIP ----

def eip_rec(alloc):
    return rec(c.WASTE_EIP_UNASSOCIATED, f"arn:aws:ec2:{SG}:{ACCOUNT}:elastic-ip/{alloc}", c.RESOURCE_EIP)


def test_eip_unassociated_no_dns_is_match(aws):
    alloc = boto3.client("ec2", region_name=SG).allocate_address(Domain="vpc")["AllocationId"]
    r = rc.recheck(eip_rec(alloc), settings(), later())
    assert r.result == c.MATCH and r.facts["dns_referenced"] is False


def test_eip_with_a_record_is_match_but_dns_referenced(aws):
    ec2 = boto3.client("ec2", region_name=SG)
    addr = ec2.allocate_address(Domain="vpc")
    r53 = boto3.client("route53", region_name="us-east-1")
    zone = r53.create_hosted_zone(Name="finops.test.", CallerReference="z1")["HostedZone"]["Id"]
    r53.change_resource_record_sets(HostedZoneId=zone, ChangeBatch={"Changes": [{
        "Action": "CREATE", "ResourceRecordSet": {"Name": "app.finops.test.", "Type": "A", "TTL": 60,
                                                  "ResourceRecords": [{"Value": addr["PublicIp"]}]}}]})
    r = rc.recheck(eip_rec(addr["AllocationId"]), settings(), later())
    assert r.result == c.MATCH and r.facts["dns_referenced"] is True
    assert r.facts["dns_records"] == ["app.finops.test."]


def test_eip_associated_is_clear(aws):
    ec2 = boto3.client("ec2", region_name=SG)
    alloc = ec2.allocate_address(Domain="vpc")["AllocationId"]
    ec2.associate_address(AllocationId=alloc, InstanceId=instance())
    assert rc.recheck(eip_rec(alloc), settings(), later()).result == c.CLEAR


def test_eip_route53_failure_is_unknown(aws, monkeypatch):
    alloc = boto3.client("ec2", region_name=SG).allocate_address(Domain="vpc")["AllocationId"]

    def boom(_ip):
        raise ClientError({"Error": {"Code": "AccessDenied", "Message": "no"}}, "ListHostedZones")

    monkeypatch.setattr(rc, "dns_names_for", boom)
    assert rc.recheck(eip_rec(alloc), settings(), later()).result == c.UNKNOWN


# ----------------------------------------------------------------- EC2 ----

def test_ec2_idle_is_match(aws, metrics):
    metrics.values = {"cpu": [1.0] * 12}
    r = rc.recheck(inst_rec(instance()), settings(), later())
    assert r.result == c.MATCH and r.facts["cpu_average"] == 1.0 and r.facts["judged_over_hours"] == 1


def test_ec2_busy_is_clear(aws, metrics):
    metrics.values = {"cpu": [9.0] * 12}
    assert rc.recheck(inst_rec(instance()), settings(), later()).result == c.CLEAR


def test_ec2_metrics_withheld_is_unknown(aws, metrics):
    """M3: a re-check that returns UNKNOWN (metrics withheld) leaves the resource untouched."""
    metrics.values = {"cpu": []}
    r = rc.recheck(inst_rec(instance()), settings(), later())
    assert r.result == c.UNKNOWN and "missing metric data" in r.reason


def test_ec2_sparse_metrics_is_unknown(aws, metrics):
    metrics.values = {"cpu": [1.0] * 5}          # 5 of 12 periods, under half
    assert rc.recheck(inst_rec(instance()), settings(), later()).result == c.UNKNOWN


def test_ec2_stopped_is_clear(aws, metrics):
    i = instance()
    boto3.client("ec2", region_name=SG).stop_instances(InstanceIds=[i])
    assert rc.recheck(inst_rec(i), settings(), later()).result == c.CLEAR


def test_ec2_too_young_is_unknown(aws, metrics):
    metrics.values = {"cpu": [1.0] * 12}
    r = rc.recheck(inst_rec(instance()), settings(), dt.datetime.now(dt.timezone.utc))
    assert r.result == c.UNKNOWN


# ----------------------------------------------------------------- RDS ----

def db(identifier="finops-s4", tags=None):
    rds = boto3.client("rds", region_name=SG)
    return rds.create_db_instance(DBInstanceIdentifier=identifier, DBInstanceClass="db.t4g.micro",
                                  Engine="postgres", AllocatedStorage=20, MasterUsername="u",
                                  MasterUserPassword="password123",
                                  Tags=[{"Key": k, "Value": v} for k, v in (tags or {}).items()],
                                  )["DBInstance"]["DBInstanceArn"]


def db_rec(arn, waste=c.WASTE_RDS_IDLE, **extra):
    return rec(waste, arn, c.RESOURCE_RDS_INSTANCE, **extra)


def test_rds_idle_is_match(aws, metrics):
    metrics.values = {"conn": [0] * 12, "cpu": [1.0] * 12}
    r = rc.recheck(db_rec(db()), settings(), later())
    assert r.result == c.MATCH and r.facts["max_connections"] == 0


def test_rds_with_connections_is_clear(aws, metrics):
    metrics.values = {"conn": [0, 2], "cpu": [1.0] * 12}
    assert rc.recheck(db_rec(db()), settings(), later()).result == c.CLEAR


def test_rds_missing_metrics_is_unknown(aws, metrics):
    metrics.values = {"conn": [], "cpu": []}
    assert rc.recheck(db_rec(db()), settings(), later()).result == c.UNKNOWN


def test_rds_after_a_framework_stop_is_judged_over_recheck_hours(aws, metrics):
    s = load_settings({"AWS_REGION": SG})          # STANDARD: observation 168 h, re-check 24 h
    rc.recheck(db_rec(db("a")), s, later())
    rc.recheck(db_rec(db("b"), stop_cycles=1), s, later())
    windows = [end - start for start, end, _q in metrics.calls]
    assert windows == [dt.timedelta(hours=168), dt.timedelta(hours=24)]


def test_rds_stopped_is_clear(aws, metrics):
    arn = db()
    boto3.client("rds", region_name=SG).stop_db_instance(DBInstanceIdentifier="finops-s4")
    assert rc.recheck(db_rec(arn), settings(), later()).result == c.CLEAR


def test_rds_deleted_is_clear(aws, metrics):
    arn = db()
    boto3.client("rds", region_name=SG).delete_db_instance(DBInstanceIdentifier="finops-s4",
                                                          SkipFinalSnapshot=True)
    assert rc.recheck(db_rec(arn), settings(), later()).result == c.CLEAR


# ------------------------------------------------------------- untagged ----

@pytest.mark.parametrize("tags, expected", [
    ({}, c.MATCH), ({"CostCenter": "  "}, c.MATCH), ({"costcenter": "x"}, c.MATCH),
    ({"CostCenter": "unassigned"}, c.CLEAR),
])
def test_untagged_volume(aws, tags, expected):
    assert rc.recheck(vol_rec(volume(tags), c.WASTE_UNTAGGED), settings(), later()).result == expected


def test_untagged_instance_and_db(aws):
    assert rc.recheck(inst_rec(instance(), c.WASTE_UNTAGGED), settings(), later()).result == c.MATCH
    assert rc.recheck(db_rec(db(tags={"CostCenter": "a"}), c.WASTE_UNTAGGED), settings(), later()).result == c.CLEAR
