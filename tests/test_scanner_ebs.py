"""finops-scanner-ebs (Plan 6.0_Final Phase 2 unit tests, pytest + moto)."""
import datetime as dt
from types import SimpleNamespace

import boto3
import pytest
from botocore.exceptions import ClientError

from finops_common import constants as c
from finops_common.settings import load_settings
from finops_common.state import StateStore, iso, record_key, utc_now
from scanner_ebs import app

SG, US = "ap-southeast-1", "us-east-1"
ACCOUNT = "123456789012"
TEST_ENV = {"AWS_REGION": SG, "PROFILE": "TEST", "SCAN_REGIONS": SG}


def settings(**env):
    return load_settings({**TEST_ENV, **env})


@pytest.fixture
def store(state_table, log):
    return StateStore(state_table.name, log, dynamodb=boto3.resource("dynamodb"))


def make_volume(region=SG, size=1, tags=None):
    ec2 = boto3.client("ec2", region_name=region)
    kwargs = {"AvailabilityZone": f"{region}a", "Size": size, "VolumeType": "gp3"}
    if tags:
        kwargs["TagSpecifications"] = [{"ResourceType": "volume",
                                        "Tags": [{"Key": k, "Value": v} for k, v in tags.items()]}]
    return ec2.create_volume(**kwargs)["VolumeId"]


def arn(vol_id, region=SG):
    return f"arn:aws:ec2:{region}:{ACCOUNT}:volume/{vol_id}"


def run(store, log, s=None, **kw):
    return app.run(s or settings(), store, log, ACCOUNT, rule_name="ec2-volume-inuse-check", **kw)


@pytest.fixture
def no_config(monkeypatch):
    """moto does not serve Config rule evaluations; default to 'no evidence'."""
    monkeypatch.setattr(app, "config_evidence", lambda *_: {})


# ------------------------------------------------------ decision, no AWS ----

def test_evaluate_sets_cost_and_attributes():
    vol = {"VolumeId": "vol-1", "VolumeType": "gp3", "Size": 1,
           "CreateTime": dt.datetime(2026, 11, 23, tzinfo=dt.timezone.utc), "Tags": []}
    o = app.evaluate(vol, SG, ACCOUNT, {"vol-1": "NON_COMPLIANT"})
    assert o.result == c.MATCH and o.resource_arn == arn("vol-1")
    assert o.attributes == {"volume_type": "gp3", "size_gib": 1,
                            "volume_created": "2026-11-23T00:00:00Z",
                            "config_inuse_check": "NON_COMPLIANT"}
    assert o.est_daily_cost_usd == pytest.approx(0.096 * 12 / 365, abs=1e-6)  # rounded to 6 places


def test_evaluate_without_evidence_leaves_attribute_out():
    o = app.evaluate({"VolumeId": "vol-2", "VolumeType": "gp3", "Size": 1}, SG, ACCOUNT, {})
    assert "config_inuse_check" not in o.attributes


def test_account_from_context():
    ctx = SimpleNamespace(invoked_function_arn="arn:aws:lambda:ap-southeast-1:048792022733:function:finops-scanner-ebs")
    assert app.account_from_context(ctx) == "048792022733"


# ------------------------------------------------------ end to end, moto ----

def test_loose_volume_detected_attached_volume_not(store, log, no_config):
    loose = make_volume()
    used = make_volume()
    ec2 = boto3.client("ec2", region_name=SG)
    image = ec2.describe_images(Owners=["amazon"])["Images"][0]["ImageId"]
    iid = ec2.run_instances(ImageId=image, InstanceType="t3.micro", MinCount=1, MaxCount=1,
                            Placement={"AvailabilityZone": f"{SG}a"})["Instances"][0]["InstanceId"]
    ec2.attach_volume(VolumeId=used, InstanceId=iid, Device="/dev/sdf")

    summary = run(store, log)
    rec = store.get(arn(loose), c.WASTE_EBS_UNATTACHED)
    assert rec["status"] == c.DETECTED and rec["volume_type"] == "gp3" and rec["size_gib"] == 1
    assert store.get(arn(used), c.WASTE_EBS_UNATTACHED) is None
    assert summary["results"] == {c.MATCH: 1} and summary["errors"] == 0


def test_attaching_loose_volume_resolves_on_next_run(store, log, no_config):
    """M2: attaching the loose volume turns its record RESOLVED on the next run."""
    vol = make_volume()
    run(store, log)
    ec2 = boto3.client("ec2", region_name=SG)
    image = ec2.describe_images(Owners=["amazon"])["Images"][0]["ImageId"]
    iid = ec2.run_instances(ImageId=image, InstanceType="t3.micro", MinCount=1, MaxCount=1,
                            Placement={"AvailabilityZone": f"{SG}a"})["Instances"][0]["InstanceId"]
    ec2.attach_volume(VolumeId=vol, InstanceId=iid, Device="/dev/sdf")
    summary = run(store, log)
    assert summary["resolved_missing"] == 1
    assert store.get(arn(vol), c.WASTE_EBS_UNATTACHED)["status"] == c.RESOLVED


def test_deleted_volume_resolves(store, log, no_config):
    vol = make_volume()
    run(store, log)
    boto3.client("ec2", region_name=SG).delete_volume(VolumeId=vol)
    run(store, log)
    assert store.get(arn(vol), c.WASTE_EBS_UNATTACHED)["status"] == c.RESOLVED


def test_detached_again_is_detected_again(store, log, no_config):
    """RESOLVED -> DETECTED restarts first_seen (feeds the M3 'appears in a new digest' check)."""
    vol = make_volume()
    t0 = utc_now()
    run(store, log, now=t0)
    store.transition(arn(vol), c.WASTE_EBS_UNATTACHED, c.DETECTED, c.RESOLVED, actor="scanner")
    t1 = t0 + dt.timedelta(hours=3)
    run(store, log, now=t1)
    rec = store.get(arn(vol), c.WASTE_EBS_UNATTACHED)
    assert rec["status"] == c.DETECTED and rec["first_seen"] == iso(t1)


def test_us_east_1_volume_detected_from_home_region(store, log, no_config):
    """S6 / M2: a loose volume in us-east-1 is detected by the home-region function."""
    vol = make_volume(region=US)
    summary = run(store, log, s=settings(SCAN_REGIONS=f"{SG},{US}"))
    rec = store.get(arn(vol, US), c.WASTE_EBS_UNATTACHED)
    assert rec["status"] == c.DETECTED and rec["region"] == US
    assert summary["regions_clean"] == [SG, US]


def test_failed_region_leaves_its_records_untouched(store, log, no_config, monkeypatch):
    us_arn = arn("vol-0useast", US)
    store.put_new({**record_key(us_arn, c.WASTE_EBS_UNATTACHED), "resource_type": "ebs-volume",
                   "region": US, "status": c.DETECTED, "first_seen": iso(utc_now()),
                   "last_seen": iso(utc_now()), "consecutive_hits": 1})
    real = app.describe_available

    def blocked(region):
        if region == US:
            raise PermissionError("explicit deny on test copy of the role")
        return real(region)
    monkeypatch.setattr(app, "describe_available", blocked)
    summary = run(store, log, s=settings(SCAN_REGIONS=f"{SG},{US}"))
    assert US in summary["regions_failed"]
    assert store.get(us_arn, c.WASTE_EBS_UNATTACHED)["status"] == c.DETECTED


def test_excluded_volume_recorded_as_excluded(store, log, no_config):
    vol = make_volume(tags={"finops-exclude": "true"})
    run(store, log)
    assert store.get(arn(vol), c.WASTE_EBS_UNATTACHED)["status"] == c.EXCLUDED


def test_config_evidence_read_in_home_region_only(store, log, monkeypatch):
    sg_vol = make_volume()
    us_vol = make_volume(region=US)
    calls = []

    def fake_evidence(region, rule, _log):
        calls.append((region, rule))
        return {sg_vol: "NON_COMPLIANT"}
    monkeypatch.setattr(app, "config_evidence", fake_evidence)
    run(store, log, s=settings(SCAN_REGIONS=f"{SG},{US}"))
    assert calls == [(SG, "ec2-volume-inuse-check")]
    assert store.get(arn(sg_vol), c.WASTE_EBS_UNATTACHED)["config_inuse_check"] == "NON_COMPLIANT"
    assert "config_inuse_check" not in store.get(arn(us_vol, US), c.WASTE_EBS_UNATTACHED)


def test_config_failure_keeps_detection(store, log, monkeypatch, capsys):
    vol = make_volume()

    class Boom:
        def get_compliance_details_by_config_rule(self, **_):
            raise ClientError({"Error": {"Code": "NoSuchConfigRuleException", "Message": "x"}},
                              "GetComplianceDetailsByConfigRule")
    real_client = app.client
    monkeypatch.setattr(app, "client", lambda svc, region: Boom() if svc == "config" else real_client(svc, region))
    run(store, log)
    assert store.get(arn(vol), c.WASTE_EBS_UNATTACHED)["status"] == c.DETECTED
    assert '"event": "config_evidence_unavailable"' in capsys.readouterr().out


def test_config_evidence_parses_rule_results():
    class Fake:
        def get_compliance_details_by_config_rule(self, **kw):
            q = lambda rid, rtype: {"ResourceId": rid, "ResourceType": rtype}  # noqa: E731
            if "NextToken" not in kw:
                return {"EvaluationResults": [
                    {"EvaluationResultIdentifier": {"EvaluationResultQualifier": q("vol-a", "AWS::EC2::Volume")},
                     "ComplianceType": "NON_COMPLIANT"}], "NextToken": "t"}
            return {"EvaluationResults": [
                {"EvaluationResultIdentifier": {"EvaluationResultQualifier": q("vol-b", "AWS::EC2::Volume")},
                 "ComplianceType": "COMPLIANT"}]}
    import finops_common.log as L
    orig = app.client
    app.client = lambda *_: Fake()
    try:
        assert app.config_evidence(SG, "ec2-volume-inuse-check", L.get_logger("t")) == {
            "vol-a": "NON_COMPLIANT", "vol-b": "COMPLIANT"}
    finally:
        app.client = orig


def test_handler_reads_environment_and_context(store, monkeypatch, no_config):
    monkeypatch.setenv("PROFILE", "TEST")
    monkeypatch.setenv("SCAN_REGIONS", SG)
    monkeypatch.setenv("STATE_TABLE_NAME", store.table.name)
    vol = make_volume()
    ctx = SimpleNamespace(aws_request_id="r1",
                          invoked_function_arn=f"arn:aws:lambda:{SG}:{ACCOUNT}:function:finops-scanner-ebs")
    out = app.handler({}, ctx)
    assert out["results"] == {c.MATCH: 1}
    assert store.get(arn(vol), c.WASTE_EBS_UNATTACHED)["status"] == c.DETECTED
