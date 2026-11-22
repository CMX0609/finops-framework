"""finops-scanner-tags (Plan 6.0_Final Phase 2 unit tests, pytest + moto)."""
import datetime as dt
from types import SimpleNamespace

import boto3
import pytest

from finops_common import constants as c
from finops_common.settings import load_settings
from finops_common.state import StateStore, iso, record_key, utc_now
from scanner_ec2 import app as ec2_app
from scanner_tags import app

SG, US = "ap-southeast-1", "us-east-1"
ACCOUNT = "123456789012"


def settings(**env):
    return load_settings({"AWS_REGION": SG, "PROFILE": "TEST", "SCAN_REGIONS": SG, **env})


@pytest.fixture
def store(state_table, log):
    return StateStore(state_table.name, log, dynamodb=boto3.resource("dynamodb"))


def run(store, log, s=None, **kw):
    return app.run(s or settings(), store, log, ACCOUNT, **kw)


def tagspec(rtype, tags):
    return [{"ResourceType": rtype, "Tags": [{"Key": k, "Value": v} for k, v in tags.items()]}] if tags else []


def instance(tags=None, region=SG):
    ec2 = boto3.client("ec2", region_name=region)
    image = ec2.describe_images(Owners=["amazon"])["Images"][0]["ImageId"]
    kw = {"ImageId": image, "InstanceType": "t3.micro", "MinCount": 1, "MaxCount": 1}
    if tags:
        kw["TagSpecifications"] = tagspec("instance", tags)
    return ec2.run_instances(**kw)["Instances"][0]["InstanceId"]


def volume(tags=None, region=SG):
    kw = {"AvailabilityZone": f"{region}a", "Size": 1, "VolumeType": "gp3"}
    if tags:
        kw["TagSpecifications"] = tagspec("volume", tags)
    return boto3.client("ec2", region_name=region).create_volume(**kw)["VolumeId"]


def address(tags=None):
    kw = {"Domain": "vpc"}
    if tags:
        kw["TagSpecifications"] = tagspec("elastic-ip", tags)
    return boto3.client("ec2", region_name=SG).allocate_address(**kw)["AllocationId"]


def database(tags=None, name="finops-s4"):
    kw = dict(DBInstanceIdentifier=name, DBInstanceClass="db.t4g.micro", Engine="postgres",
              AllocatedStorage=20, StorageType="gp2", MasterUsername="finops",
              MasterUserPassword="not-a-real-pw-1")
    if tags:
        kw["Tags"] = [{"Key": k, "Value": v} for k, v in tags.items()]
    return boto3.client("rds", region_name=SG).create_db_instance(**kw)["DBInstance"]["DBInstanceArn"]


def ec2_arn(kind, ident, region=SG):
    return f"arn:aws:ec2:{region}:{ACCOUNT}:{kind}/{ident}"


def root_volumes(instance_id):
    ec2 = boto3.client("ec2", region_name=SG)
    return [v["VolumeId"] for v in ec2.describe_volumes(
        Filters=[{"Name": "attachment.instance-id", "Values": [instance_id]}])["Volumes"]]


OK = {"CostCenter": "finops-scenarios"}


# ------------------------------------------------------ decision, no AWS ----

@pytest.mark.parametrize("tags, result", [
    ({}, c.MATCH),
    ({"CostCenter": ""}, c.MATCH),
    ({"CostCenter": "   "}, c.MATCH),
    ({"costcenter": "x"}, c.MATCH),          # key is case-sensitive, like Config REQUIRED_TAGS
    ({"CostCenter": "unassigned"}, c.CLEAR),
])
def test_evaluate_tag_rules(tags, result):
    o = app.evaluate(c.RESOURCE_EBS_VOLUME, "volume/vol-1", tags, 0.096, SG, ACCOUNT, "CostCenter")
    assert o.result == result
    assert o.est_daily_cost_usd == 0.0
    assert o.attributes["untagged_daily_cost_usd"] == pytest.approx(0.096 * 12 / 365, abs=1e-6)


def test_evaluate_rds_keeps_its_own_arn():
    arn = "arn:aws:rds:ap-southeast-1:123456789012:db:finops-s4"
    assert app.evaluate(c.RESOURCE_RDS_INSTANCE, arn, {}, None, SG, ACCOUNT, "CostCenter").resource_arn == arn


# ------------------------------------------------------ end to end, moto ----

def test_s5_all_four_types_missing_costcenter_are_detected(store, log):
    """S5 shape: instance, its root volume, an address and a database, all untagged; tagged ones not."""
    iid = instance()
    vol = volume()
    alloc = address()
    db = database()
    instance(OK); volume(OK); address(OK); database(OK, name="finops-tagged")
    summary = run(store, log)
    for arn in (ec2_arn("instance", iid), ec2_arn("volume", vol), ec2_arn("elastic-ip", alloc), db):
        assert store.get(arn, c.WASTE_UNTAGGED)["status"] == c.DETECTED, arn
    for root in root_volumes(iid):   # S1r: the root volume is scored on its own
        assert store.get(ec2_arn("volume", root), c.WASTE_UNTAGGED)["status"] == c.DETECTED
    by_type = summary["untagged_by_type"]
    assert by_type["eip"] == 1 and by_type["rds-instance"] == 1 and by_type["ec2-instance"] == 1
    assert by_type["ebs-volume"] >= 2


def test_tagging_resolves_on_next_run(store, log):
    vol = volume()
    run(store, log)
    boto3.client("ec2", region_name=SG).create_tags(Resources=[vol], Tags=[{"Key": "CostCenter", "Value": "unassigned"}])
    run(store, log)
    rec = store.get(ec2_arn("volume", vol), c.WASTE_UNTAGGED)
    assert rec["status"] == c.RESOLVED and rec["consecutive_hits"] == 0


def test_terminated_instance_resolves(store, log):
    iid = instance()
    run(store, log)
    boto3.client("ec2", region_name=SG).terminate_instances(InstanceIds=[iid])
    run(store, log)
    assert store.get(ec2_arn("instance", iid), c.WASTE_UNTAGGED)["status"] == c.RESOLVED


def test_excluded_resource_recorded_as_excluded(store, log):
    vol = volume({"finops-exclude": "true"})
    run(store, log)
    assert store.get(ec2_arn("volume", vol), c.WASTE_UNTAGGED)["status"] == c.EXCLUDED


def test_failed_region_leaves_its_records_untouched(store, log, monkeypatch):
    us_arn = ec2_arn("volume", "vol-0us", US)
    store.put_new({**record_key(us_arn, c.WASTE_UNTAGGED), "resource_type": "ebs-volume",
                   "region": US, "status": c.DETECTED, "first_seen": iso(utc_now()),
                   "last_seen": iso(utc_now()), "consecutive_hits": 1})
    real = app.describe_region

    def blocked(region):
        if region == US:
            raise PermissionError("rds:DescribeDBInstances denied")  # one of four calls failing is enough
        return real(region)
    monkeypatch.setattr(app, "describe_region", blocked)
    summary = run(store, log, s=settings(SCAN_REGIONS=f"{SG},{US}"))
    assert US in summary["regions_failed"]
    assert store.get(us_arn, c.WASTE_UNTAGGED)["status"] == c.DETECTED


def test_s1_idle_and_untagged_are_two_records(store, log):
    """Deviation D7 end to end: the EC2 and tag scanners both record the same instance."""
    iid = instance()
    now = utc_now() + dt.timedelta(hours=2)
    boto3.client("cloudwatch", region_name=SG).put_metric_data(Namespace="AWS/EC2", MetricData=[
        {"MetricName": "CPUUtilization", "Value": 0.4, "Timestamp": now - dt.timedelta(minutes=m),
         "Dimensions": [{"Name": "InstanceId", "Value": iid}]} for m in range(1, 60, 5)])
    ec2_app.run(settings(), store, log, now=now)
    run(store, log, now=now)
    arn = ec2_arn("instance", iid)
    assert store.get(arn, c.WASTE_EC2_IDLE)["status"] == c.DETECTED
    assert store.get(arn, c.WASTE_UNTAGGED)["status"] == c.DETECTED


def test_handler_uses_account_from_context(store, monkeypatch):
    monkeypatch.setenv("PROFILE", "TEST")
    monkeypatch.setenv("SCAN_REGIONS", SG)
    monkeypatch.setenv("STATE_TABLE_NAME", store.table.name)
    vol = volume()
    ctx = SimpleNamespace(aws_request_id="r1",
                          invoked_function_arn=f"arn:aws:lambda:{SG}:{ACCOUNT}:function:finops-scanner-tags")
    out = app.handler({}, ctx)
    assert out["required_tag"] == "CostCenter"
    assert store.get(ec2_arn("volume", vol), c.WASTE_UNTAGGED)["status"] == c.DETECTED
