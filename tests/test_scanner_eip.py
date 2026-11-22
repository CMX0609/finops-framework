"""finops-scanner-eip (Plan 6.0_Final Phase 2 unit tests, pytest + moto)."""
from types import SimpleNamespace

import boto3
import pytest

from finops_common import constants as c
from finops_common.settings import load_settings
from finops_common.state import StateStore, iso, record_key, utc_now
from scanner_eip import app

SG, US = "ap-southeast-1", "us-east-1"
ACCOUNT = "123456789012"


def settings(**env):
    return load_settings({"AWS_REGION": SG, "PROFILE": "TEST", "SCAN_REGIONS": SG, **env})


@pytest.fixture
def store(state_table, log):
    return StateStore(state_table.name, log, dynamodb=boto3.resource("dynamodb"))


def allocate(region=SG, tags=None):
    ec2 = boto3.client("ec2", region_name=region)
    kwargs = {"Domain": "vpc"}
    if tags:
        kwargs["TagSpecifications"] = [{"ResourceType": "elastic-ip",
                                        "Tags": [{"Key": k, "Value": v} for k, v in tags.items()]}]
    a = ec2.allocate_address(**kwargs)
    return a["AllocationId"], a["PublicIp"]


def arn(alloc, region=SG):
    return f"arn:aws:ec2:{region}:{ACCOUNT}:elastic-ip/{alloc}"


def a_record(ip, name="app.finops-test.internal.", private=True):
    r53 = boto3.client("route53", region_name=US)
    kwargs = {"Name": "finops-test.internal", "CallerReference": name + ip}
    if private:
        vpc = boto3.client("ec2", region_name=SG).describe_vpcs()["Vpcs"][0]["VpcId"]
        kwargs.update(VPC={"VPCRegion": SG, "VPCId": vpc}, HostedZoneConfig={"PrivateZone": True})
    zone = r53.create_hosted_zone(**kwargs)["HostedZone"]["Id"]
    r53.change_resource_record_sets(HostedZoneId=zone, ChangeBatch={"Changes": [{
        "Action": "CREATE", "ResourceRecordSet": {
            "Name": name, "Type": "A", "TTL": 60, "ResourceRecords": [{"Value": ip}]}}]})


def run(store, log, s=None, **kw):
    return app.run(s or settings(), store, log, ACCOUNT, **kw)


def instance(region=SG):
    ec2 = boto3.client("ec2", region_name=region)
    image = ec2.describe_images(Owners=["amazon"])["Images"][0]["ImageId"]
    return ec2.run_instances(ImageId=image, InstanceType="t3.micro", MinCount=1, MaxCount=1)["Instances"][0]["InstanceId"]


# ------------------------------------------------------ decision, no AWS ----

def test_evaluate_unassociated_matches_with_cost():
    o = app.evaluate({"AllocationId": "eipalloc-1", "PublicIp": "203.0.113.5"}, SG, ACCOUNT, {})
    assert o.result == c.MATCH and o.resource_arn == arn("eipalloc-1")
    assert o.attributes == {"public_ip": "203.0.113.5", "dns_referenced": False}
    assert o.est_daily_cost_usd == pytest.approx(0.005 * 730 * 12 / 365, abs=1e-6)


def test_evaluate_associated_clears():
    o = app.evaluate({"AllocationId": "eipalloc-1", "PublicIp": "203.0.113.5",
                      "AssociationId": "eipassoc-1"}, SG, ACCOUNT, {})
    assert (o.result, o.active) == (c.CLEAR, True)


def test_evaluate_dns_reference():
    o = app.evaluate({"AllocationId": "eipalloc-1", "PublicIp": "203.0.113.5"}, SG, ACCOUNT,
                     {"203.0.113.5": ["app.example.com."]})
    assert o.attributes["dns_referenced"] is True
    assert o.attributes["dns_records"] == ["app.example.com."]


def test_evaluate_without_dns_is_unknown():
    o = app.evaluate({"AllocationId": "eipalloc-1", "PublicIp": "203.0.113.5"}, SG, ACCOUNT, None)
    assert o.result == c.UNKNOWN and "dns_referenced" not in o.attributes


# ------------------------------------------------------ end to end, moto ----

def test_unassociated_detected_associated_not(store, log, aws):
    loose, _ = allocate()
    used, _ = allocate()
    boto3.client("ec2", region_name=SG).associate_address(AllocationId=used, InstanceId=instance())
    summary = run(store, log)
    rec = store.get(arn(loose), c.WASTE_EIP_UNASSOCIATED)
    assert rec["status"] == c.DETECTED and rec["dns_referenced"] is False
    assert store.get(arn(used), c.WASTE_EIP_UNASSOCIATED) is None
    assert summary["results"] == {c.MATCH: 1, c.CLEAR: 1} and summary["route53_checked"] is True


def test_associating_resolves(store, log, aws):
    alloc, _ = allocate()
    run(store, log)
    boto3.client("ec2", region_name=SG).associate_address(AllocationId=alloc, InstanceId=instance())
    run(store, log)
    assert store.get(arn(alloc), c.WASTE_EIP_UNASSOCIATED)["status"] == c.RESOLVED


def test_released_address_resolves(store, log, aws):
    alloc, _ = allocate()
    run(store, log)
    boto3.client("ec2", region_name=SG).release_address(AllocationId=alloc)
    summary = run(store, log)
    assert summary["resolved_missing"] == 1
    assert store.get(arn(alloc), c.WASTE_EIP_UNASSOCIATED)["status"] == c.RESOLVED


def test_route53_a_record_sets_dns_referenced(store, log, aws):
    """S3n / M2: an Elastic IP with a matching Route 53 A record is flagged dns_referenced=true."""
    alloc, ip = allocate()
    other, _ = allocate()
    a_record(ip)
    run(store, log)
    rec = store.get(arn(alloc), c.WASTE_EIP_UNASSOCIATED)
    assert rec["dns_referenced"] is True and rec["dns_records"] == ["app.finops-test.internal."]
    assert store.get(arn(other), c.WASTE_EIP_UNASSOCIATED)["dns_referenced"] is False


def test_route53_failure_makes_every_address_unknown(store, log, aws, monkeypatch, capsys):
    allocate()

    def boom():
        raise PermissionError("route53 denied")
    monkeypatch.setattr(app, "dns_a_records", boom)
    summary = run(store, log)
    assert summary["route53_checked"] is False and summary["results"] == {c.UNKNOWN: 1}
    assert store.table.scan()["Items"] == []
    assert '"event": "route53_lookup_failed"' in capsys.readouterr().out


def test_us_east_1_address_detected_from_home_region(store, log, aws):
    alloc, _ = allocate(region=US)
    run(store, log, s=settings(SCAN_REGIONS=f"{SG},{US}"))
    assert store.get(arn(alloc, US), c.WASTE_EIP_UNASSOCIATED)["region"] == US


def test_failed_region_leaves_its_records_untouched(store, log, aws, monkeypatch):
    us_arn = arn("eipalloc-0us", US)
    store.put_new({**record_key(us_arn, c.WASTE_EIP_UNASSOCIATED), "resource_type": "eip",
                   "region": US, "status": c.DETECTED, "first_seen": iso(utc_now()),
                   "last_seen": iso(utc_now()), "consecutive_hits": 1})
    real = app.describe_addresses

    def blocked(region):
        if region == US:
            raise PermissionError("explicit deny on test copy of the role")
        return real(region)
    monkeypatch.setattr(app, "describe_addresses", blocked)
    summary = run(store, log, s=settings(SCAN_REGIONS=f"{SG},{US}"))
    assert US in summary["regions_failed"]
    assert store.get(us_arn, c.WASTE_EIP_UNASSOCIATED)["status"] == c.DETECTED


def test_excluded_address_recorded_as_excluded(store, log, aws):
    alloc, _ = allocate(tags={"finops-exclude": "true"})
    run(store, log)
    assert store.get(arn(alloc), c.WASTE_EIP_UNASSOCIATED)["status"] == c.EXCLUDED


def test_handler_uses_account_from_context(store, monkeypatch, aws):
    monkeypatch.setenv("PROFILE", "TEST")
    monkeypatch.setenv("SCAN_REGIONS", SG)
    monkeypatch.setenv("STATE_TABLE_NAME", store.table.name)
    alloc, _ = allocate()
    ctx = SimpleNamespace(aws_request_id="r1",
                          invoked_function_arn=f"arn:aws:lambda:{SG}:{ACCOUNT}:function:finops-scanner-eip")
    assert app.handler({}, ctx)["results"] == {c.MATCH: 1}
    assert store.get(arn(alloc), c.WASTE_EIP_UNASSOCIATED)["status"] == c.DETECTED
