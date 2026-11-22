"""finops-scanner-ec2 (Plan 6.0_Final Phase 2 unit tests, pytest + moto)."""
import datetime as dt

import boto3
import pytest

from finops_common import constants as c
from finops_common.settings import load_settings
from finops_common.state import StateStore, iso, record_key, utc_now
from scanner_ec2 import app

SG, US = "ap-southeast-1", "us-east-1"
TEST_ENV = {"AWS_REGION": SG, "PROFILE": "TEST", "SCAN_REGIONS": SG}
LAUNCH = dt.datetime(2026, 11, 23, 0, 0, tzinfo=dt.timezone.utc)
NOW = LAUNCH + dt.timedelta(hours=2)


def settings(**env):
    return load_settings({**TEST_ENV, **env})


def inst(state="running", itype="t3.micro", root="ebs", tags=None, launched=LAUNCH):
    return {"InstanceId": "i-0abc", "InstanceType": itype, "State": {"Name": state},
            "RootDeviceType": root, "LaunchTime": launched, "_owner": "123456789012",
            "Tags": [{"Key": k, "Value": v} for k, v in (tags or {}).items()]}


def cpu(avg, points=12):
    return lambda *_: (avg, points)


def ev(instance, cpu_fn=cpu(1.0), type_info=None, s=None):
    return app.evaluate(instance, type_info or {}, SG, s or settings(), NOW, cpu_fn)


# ------------------------------------------------------ decision, no AWS ----

def test_idle_running_instance_matches():
    o = ev(inst())
    assert o.result == c.MATCH
    assert o.resource_arn == "arn:aws:ec2:ap-southeast-1:123456789012:instance/i-0abc"
    assert o.attributes["storage_class"] == c.STORAGE_EBS
    assert o.est_daily_cost_usd == pytest.approx(0.0132 * 730 * 12 / 365, rel=1e-6)


def test_busy_running_instance_clears_and_is_active():
    o = ev(inst(), cpu(9.0))
    assert (o.result, o.active) == (c.CLEAR, True)


def test_threshold_is_strictly_below():
    assert ev(inst(), cpu(5.0)).result == c.CLEAR
    assert ev(inst(), cpu(4.99)).result == c.MATCH


@pytest.mark.parametrize("state", ["stopped", "stopping", "terminated", "shutting-down"])
def test_inactive_states_clear_without_reading_metrics(state):
    def must_not_call(*_):
        raise AssertionError("metrics read for an inactive instance")
    o = ev(inst(state), must_not_call)
    assert (o.result, o.active) == (c.CLEAR, False)


def test_pending_is_unknown():
    assert ev(inst("pending")).result == c.UNKNOWN


def test_running_less_than_window_is_unknown():
    o = ev(inst(launched=NOW - dt.timedelta(minutes=30)))
    assert o.result == c.UNKNOWN and "window" in o.reason


def test_missing_metric_data_is_unknown():
    assert ev(inst(), cpu(None, 0)).result == c.UNKNOWN


def test_sparse_metric_data_is_unknown():
    assert ev(inst(), cpu(0.5, 5)).result == c.UNKNOWN   # 5 of 12 periods
    assert ev(inst(), cpu(0.5, 6)).result == c.MATCH     # half is enough


def test_metric_call_failure_is_unknown():
    def boom(*_):
        raise TimeoutError("read timeout")
    o = ev(inst(), boom)
    assert o.result == c.UNKNOWN and "GetMetricData failed" in o.reason


def test_standard_profile_uses_168_hour_window_and_hourly_periods():
    s = load_settings({"AWS_REGION": SG})
    seen = {}

    def spy(_id, start, end, period):
        seen.update(span=end - start, period=period)
        return 1.0, 168
    app.evaluate(inst(launched=NOW - dt.timedelta(days=8)), {}, SG, s, NOW, spy)
    assert seen == {"span": dt.timedelta(hours=168), "period": 3600}


def test_excluded_tag_is_passed_on():
    assert ev(inst(tags={"finops-exclude": "true"})).excluded is True
    assert ev(inst(tags={"finops-exclude": "false"})).excluded is False


def test_instance_store_root_is_classified():
    """S8: instance-store roots are hard to launch live, so they are covered here."""
    assert ev(inst(root="instance-store")).attributes["storage_class"] == c.STORAGE_INSTANCE_STORE


def test_local_nvme_is_classified():
    """S8d: an EBS-backed d type (c5d) carries local NVMe."""
    o = ev(inst(itype="c5d.large"), type_info={"c5d.large": {"InstanceStorageSupported": True}})
    assert o.attributes["storage_class"] == c.STORAGE_LOCAL_NVME


def test_unpriced_type_has_no_cost():
    assert ev(inst(itype="x2iedn.32xlarge")).est_daily_cost_usd is None


# ------------------------------------------------------ end to end, moto ----

@pytest.fixture
def store(state_table, log):
    return StateStore(state_table.name, log, dynamodb=boto3.resource("dynamodb"))


def launch(region=SG, tags=None):
    ec2 = boto3.client("ec2", region_name=region)
    image = ec2.describe_images(Owners=["amazon"])["Images"][0]["ImageId"]
    kwargs = {"ImageId": image, "InstanceType": "t3.micro", "MinCount": 1, "MaxCount": 1}
    if tags:
        kwargs["TagSpecifications"] = [{"ResourceType": "instance",
                                        "Tags": [{"Key": k, "Value": v} for k, v in tags.items()]}]
    i = ec2.run_instances(**kwargs)["Instances"][0]
    return i["InstanceId"], i["LaunchTime"]


def put_cpu(instance_id, value, end, region=SG, minutes=60):
    cw = boto3.client("cloudwatch", region_name=region)
    data = [{"MetricName": "CPUUtilization", "Value": value, "Unit": "Percent",
             "Timestamp": end - dt.timedelta(minutes=m),
             "Dimensions": [{"Name": "InstanceId", "Value": instance_id}]}
            for m in range(1, minutes, 5)]
    cw.put_metric_data(Namespace="AWS/EC2", MetricData=data)


def arn(instance_id, region=SG):
    return f"arn:aws:ec2:{region}:123456789012:instance/{instance_id}"


def run_now(store, log, s=None, regions=None):
    """A run two hours after the instances launched, so the 1 h TEST window is complete."""
    now = utc_now() + dt.timedelta(hours=2)
    return app.run(s or settings(), store, log, now=now, regions=regions), now


def test_idle_detected_busy_not_detected(store, log):
    idle, _ = launch()
    busy, _ = launch()
    now = utc_now() + dt.timedelta(hours=2)
    put_cpu(idle, 0.4, now)
    put_cpu(busy, 9.0, now)
    summary = app.run(settings(), store, log, now=now)
    rec = store.get(arn(idle), c.WASTE_EC2_IDLE)
    assert rec["status"] == c.DETECTED and rec["storage_class"] == "ebs"
    assert store.get(arn(busy), c.WASTE_EC2_IDLE) is None
    assert summary["results"] == {c.MATCH: 1, c.CLEAR: 1}
    assert summary["regions_clean"] == [SG] and summary["errors"] == 0


def test_busy_again_clears_down_to_resolved(store, log):
    iid, _ = launch()
    now = utc_now() + dt.timedelta(hours=2)
    put_cpu(iid, 0.4, now)
    app.run(settings(), store, log, now=now)
    later = now + dt.timedelta(hours=2)
    put_cpu(iid, 30.0, later)
    app.run(settings(), store, log, now=later)
    rec = store.get(arn(iid), c.WASTE_EC2_IDLE)
    assert rec["status"] == c.RESOLVED and rec["consecutive_hits"] == 0


def test_stopped_by_hand_resolves(store, log):
    """M2: stopping the idle instance outside the framework turns its record RESOLVED."""
    iid, _ = launch()
    now = utc_now() + dt.timedelta(hours=2)
    put_cpu(iid, 0.4, now)
    app.run(settings(), store, log, now=now)
    boto3.client("ec2", region_name=SG).stop_instances(InstanceIds=[iid])
    app.run(settings(), store, log, now=now + dt.timedelta(hours=1))
    assert store.get(arn(iid), c.WASTE_EC2_IDLE)["status"] == c.RESOLVED


def test_running_instance_without_metrics_is_unknown_and_unchanged(store, log):
    iid, _ = launch()
    summary, _ = run_now(store, log)
    assert summary["results"] == {c.UNKNOWN: 1}
    assert store.get(arn(iid), c.WASTE_EC2_IDLE) is None


def test_failed_region_leaves_its_records_untouched(store, log, monkeypatch):
    us_arn = arn("i-0useast", US)
    store.put_new({**record_key(us_arn, c.WASTE_EC2_IDLE), "resource_type": "ec2-instance",
                   "region": US, "status": c.DETECTED, "first_seen": iso(utc_now()),
                   "last_seen": iso(utc_now()), "consecutive_hits": 1})
    real = app.describe_region

    def blocked(region):
        if region == US:
            raise PermissionError("explicit deny on test copy of the role")
        return real(region)
    monkeypatch.setattr(app, "describe_region", blocked)

    summary, _ = run_now(store, log, s=settings(SCAN_REGIONS=f"{SG},{US}"))
    assert US in summary["regions_failed"] and summary["regions_clean"] == [SG]
    assert store.get(us_arn, c.WASTE_EC2_IDLE)["status"] == c.DETECTED


def test_record_for_vanished_instance_is_resolved(store, log):
    gone = arn("i-0gone")
    store.put_new({**record_key(gone, c.WASTE_EC2_IDLE), "resource_type": "ec2-instance",
                   "region": SG, "status": c.DETECTED, "first_seen": iso(utc_now()),
                   "last_seen": iso(utc_now()), "consecutive_hits": 1})
    summary, _ = run_now(store, log)
    assert summary["resolved_missing"] == 1
    assert store.get(gone, c.WASTE_EC2_IDLE)["status"] == c.RESOLVED


def test_excluded_idle_instance_recorded_as_excluded(store, log):
    """S7 / M2: a finops-exclude=true resource is recorded as EXCLUDED."""
    iid, _ = launch(tags={"finops-exclude": "true"})
    now = utc_now() + dt.timedelta(hours=2)
    put_cpu(iid, 0.4, now)
    app.run(settings(), store, log, now=now)
    assert store.get(arn(iid), c.WASTE_EC2_IDLE)["status"] == c.EXCLUDED


def test_lost_conditional_write_is_skipped_and_run_succeeds(store, log, monkeypatch):
    """The remediator claims the record between the scanner's read and write."""
    iid, _ = launch()
    now = utc_now() + dt.timedelta(hours=2)
    put_cpu(iid, 0.4, now)
    app.run(settings(), store, log, now=now)
    real_get = store.get

    def get_then_claim(resource_arn, waste_type):
        item = real_get(resource_arn, waste_type)
        store.transition(resource_arn, waste_type, c.DETECTED, c.IN_PROGRESS, actor="remediator")
        return item
    monkeypatch.setattr(store, "get", get_then_claim)
    summary = app.run(settings(), store, log, now=now + dt.timedelta(minutes=5))
    assert summary["outcomes"] == {"skipped": 1} and summary["errors"] == 0
    monkeypatch.undo()
    assert store.get(arn(iid), c.WASTE_EC2_IDLE)["status"] == c.IN_PROGRESS


def test_handler_reads_environment(store, monkeypatch):
    monkeypatch.setenv("PROFILE", "TEST")
    monkeypatch.setenv("SCAN_REGIONS", SG)
    monkeypatch.setenv("STATE_TABLE_NAME", store.table.name)
    out = app.handler({}, None)
    assert out["profile"] == "TEST" and out["regions_clean"] == [SG]
