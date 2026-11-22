"""finops-scanner-rds (Plan 6.0_Final Phase 2 unit tests, pytest + moto)."""
import datetime as dt

import boto3
import pytest

from finops_common import constants as c
from finops_common.settings import load_settings
from finops_common.state import REMEDIATOR, StateStore, iso, record_key, utc_now
from scanner_rds import app

SG, US = "ap-southeast-1", "us-east-1"
CREATED = dt.datetime(2026, 11, 23, 0, 0, tzinfo=dt.timezone.utc)
NOW = CREATED + dt.timedelta(hours=2)
DB_ARN = "arn:aws:rds:ap-southeast-1:123456789012:db:finops-s4"


def settings(**env):
    return load_settings({"AWS_REGION": SG, "PROFILE": "TEST", "SCAN_REGIONS": SG, **env})


def db(status="available", created=CREATED, tags=None, cls="db.t4g.micro", engine="postgres"):
    return {"DBInstanceArn": DB_ARN, "DBInstanceIdentifier": "finops-s4", "DBInstanceStatus": status,
            "DBInstanceClass": cls, "Engine": engine, "AllocatedStorage": 20, "StorageType": "gp2",
            "InstanceCreateTime": created,
            "TagList": [{"Key": k, "Value": v} for k, v in (tags or {}).items()]}


def metrics(conn=0.0, cpu=1.0, points=12):
    return lambda *_: (conn, cpu, points)


def ev(d, fn=metrics(), remediated=None, s=None, now=NOW):
    return app.evaluate(d, SG, s or settings(), now, fn, remediated)


# ------------------------------------------------------ decision, no AWS ----

def test_idle_available_instance_matches():
    o, mark = ev(db())
    assert o.result == c.MATCH and not mark
    assert o.attributes["judged_over_hours"] == 1 and o.attributes["max_connections"] == 0
    assert o.est_daily_cost_usd == pytest.approx(0.025 * 730 * 12 / 365, abs=1e-6)


def test_any_connection_clears():
    o, _ = ev(db(), metrics(conn=1.0))
    assert (o.result, o.active) == (c.CLEAR, True)


def test_busy_cpu_clears():
    assert ev(db(), metrics(cpu=12.0))[0].result == c.CLEAR


@pytest.mark.parametrize("status", ["stopped", "stopping", "deleting"])
def test_inactive_statuses_clear_without_metrics(status):
    def must_not_call(*_):
        raise AssertionError("metrics read for an inactive instance")
    o, _ = ev(db(status), must_not_call)
    assert (o.result, o.active) == (c.CLEAR, False)


@pytest.mark.parametrize("status", ["starting", "modifying", "backing-up", "creating"])
def test_transitional_statuses_are_unknown(status):
    assert ev(db(status))[0].result == c.UNKNOWN


def test_younger_than_window_is_unknown():
    assert ev(db(created=NOW - dt.timedelta(minutes=20)))[0].result == c.UNKNOWN


def test_missing_or_sparse_metrics_unknown():
    assert ev(db(), metrics(conn=None, cpu=None, points=0))[0].result == c.UNKNOWN
    assert ev(db(), metrics(points=5))[0].result == c.UNKNOWN


def test_standard_profile_window_is_168_hours():
    seen = {}

    def spy(_id, start, end, period):
        seen.update(span=end - start, period=period)
        return 0.0, 1.0, 168
    app.evaluate(db(created=NOW - dt.timedelta(days=10)), SG, load_settings({"AWS_REGION": SG}), NOW, spy, None)
    assert seen == {"span": dt.timedelta(hours=168), "period": 3600}


def test_restart_first_seen_marks_restarted_and_waits():
    o, mark = ev(db(), remediated={"status": c.REMEDIATED})
    assert o.result == c.UNKNOWN and mark is True


def test_restart_within_recheck_window_waits():
    rem = {"status": c.REMEDIATED, "restarted_at": iso(NOW - dt.timedelta(minutes=30))}
    o, mark = ev(db(), remediated=rem)
    assert o.result == c.UNKNOWN and mark is False


def test_restart_judged_over_recheck_hours_not_observation_hours():
    """STANDARD: RdsRecheckHours 24, not RdsObservationHours 168, after a restart."""
    s = load_settings({"AWS_REGION": SG})
    rem = {"status": c.REMEDIATED, "restarted_at": iso(NOW - dt.timedelta(hours=25))}
    seen = {}

    def spy(_id, start, end, period):
        seen["span"] = end - start
        return 0.0, 1.0, 288
    o, _ = app.evaluate(db(created=NOW - dt.timedelta(days=30)), SG, s, NOW, spy, rem)
    assert seen["span"] == dt.timedelta(hours=24)
    assert o.result == c.MATCH and o.attributes["judged_over_hours"] == 24


def test_excluded_tag_passed_on():
    assert ev(db(tags={"finops-exclude": "true"}))[0].excluded is True


def test_unpriced_engine_has_no_cost():
    assert ev(db(engine="aurora-postgresql"))[0].est_daily_cost_usd is None


# ------------------------------------------------------ end to end, moto ----

@pytest.fixture
def store(state_table, log):
    return StateStore(state_table.name, log, dynamodb=boto3.resource("dynamodb"))


def create_db(name="finops-s4", region=SG, tags=None):
    rds = boto3.client("rds", region_name=region)
    kwargs = dict(DBInstanceIdentifier=name, DBInstanceClass="db.t4g.micro", Engine="postgres",
                  AllocatedStorage=20, MasterUsername="finops", MasterUserPassword="not-a-real-pw-1")
    if tags:
        kwargs["Tags"] = [{"Key": k, "Value": v} for k, v in tags.items()]
    return rds.create_db_instance(**kwargs)["DBInstance"]["DBInstanceArn"]


def put_rds(name, conn, cpu, end, minutes=60, region=SG):
    cw = boto3.client("cloudwatch", region_name=region)
    dims = [{"Name": "DBInstanceIdentifier", "Value": name}]
    data = []
    for m in range(1, minutes, 5):
        ts = end - dt.timedelta(minutes=m)
        data.append({"MetricName": "DatabaseConnections", "Value": conn, "Timestamp": ts, "Dimensions": dims})
        data.append({"MetricName": "CPUUtilization", "Value": cpu, "Timestamp": ts, "Dimensions": dims})
    cw.put_metric_data(Namespace="AWS/RDS", MetricData=data)


def later(hours=2):
    return utc_now() + dt.timedelta(hours=hours)


def test_idle_db_detected_busy_db_not(store, log):
    idle = create_db("finops-idle")
    busy = create_db("finops-busy")
    now = later()
    put_rds("finops-idle", 0, 1.0, now)
    put_rds("finops-busy", 3, 1.0, now)
    summary = app.run(settings(), store, log, now=now)
    rec = store.get(idle, c.WASTE_RDS_IDLE)
    assert rec["status"] == c.DETECTED and rec["engine"] == "postgres" and rec["stop_cycles"] == 0
    assert store.get(busy, c.WASTE_RDS_IDLE) is None
    assert summary["results"] == {c.MATCH: 1, c.CLEAR: 1}


def test_stopped_db_resolves(store, log):
    arn = create_db()
    now = later()
    put_rds("finops-s4", 0, 1.0, now)
    app.run(settings(), store, log, now=now)
    boto3.client("rds", region_name=SG).stop_db_instance(DBInstanceIdentifier="finops-s4")
    app.run(settings(), store, log, now=now + dt.timedelta(hours=1))
    assert store.get(arn, c.WASTE_RDS_IDLE)["status"] == c.RESOLVED


def test_deleted_db_resolves(store, log):
    arn = create_db()
    now = later()
    put_rds("finops-s4", 0, 1.0, now)
    app.run(settings(), store, log, now=now)
    boto3.client("rds", region_name=SG).delete_db_instance(DBInstanceIdentifier="finops-s4", SkipFinalSnapshot=True)
    summary = app.run(settings(), store, log, now=now + dt.timedelta(hours=1))
    assert summary["resolved_missing"] == 1
    assert store.get(arn, c.WASTE_RDS_IDLE)["status"] == c.RESOLVED


def _framework_stop(store, arn):
    store.transition(arn, c.WASTE_RDS_IDLE, c.DETECTED, c.IN_PROGRESS, actor=REMEDIATOR)
    store.transition(arn, c.WASTE_RDS_IDLE, c.IN_PROGRESS, c.REMEDIATED, actor=REMEDIATOR,
                     set_attrs={"action_taken": "stop"})


def test_restart_judged_over_recheck_hours_then_back_to_detected(store, log):
    """S4e path: REMEDIATED + available -> restarted_at -> idle over RdsRecheckHours -> DETECTED, stop_cycles 1."""
    arn = create_db()
    t0 = later()
    put_rds("finops-s4", 0, 1.0, t0)
    app.run(settings(), store, log, now=t0)
    _framework_stop(store, arn)          # moto instance stays 'available' = AWS restarted it

    t1 = t0 + dt.timedelta(minutes=10)
    s1 = app.run(settings(), store, log, now=t1)
    rec = store.get(arn, c.WASTE_RDS_IDLE)
    assert s1["restarts_marked"] == 1
    assert rec["status"] == c.REMEDIATED and rec["restarted_at"] == iso(t1)

    t2 = t1 + dt.timedelta(minutes=30)   # still inside the 1 h TEST re-check window
    app.run(settings(), store, log, now=t2)
    assert store.get(arn, c.WASTE_RDS_IDLE)["status"] == c.REMEDIATED

    t3 = t1 + dt.timedelta(hours=1, minutes=5)
    put_rds("finops-s4", 0, 1.0, t3)
    app.run(settings(), store, log, now=t3)
    rec = store.get(arn, c.WASTE_RDS_IDLE)
    assert rec["status"] == c.DETECTED and rec["stop_cycles"] == 1
    assert "restarted_at" not in rec


def test_restart_busy_resolves(store, log):
    arn = create_db()
    t0 = later()
    put_rds("finops-s4", 0, 1.0, t0)
    app.run(settings(), store, log, now=t0)
    _framework_stop(store, arn)
    t1 = t0 + dt.timedelta(minutes=10)
    app.run(settings(), store, log, now=t1)
    t3 = t1 + dt.timedelta(hours=1, minutes=5)
    put_rds("finops-s4", 4, 20.0, t3)
    app.run(settings(), store, log, now=t3)
    assert store.get(arn, c.WASTE_RDS_IDLE)["status"] == c.RESOLVED


def test_framework_stopped_db_still_stopped_stays_remediated(store, log):
    arn = create_db()
    t0 = later()
    put_rds("finops-s4", 0, 1.0, t0)
    app.run(settings(), store, log, now=t0)
    _framework_stop(store, arn)
    boto3.client("rds", region_name=SG).stop_db_instance(DBInstanceIdentifier="finops-s4")
    s = app.run(settings(), store, log, now=t0 + dt.timedelta(hours=1))
    assert s["restarts_marked"] == 0
    assert store.get(arn, c.WASTE_RDS_IDLE)["status"] == c.REMEDIATED


def test_failed_region_leaves_its_records_untouched(store, log, monkeypatch):
    us_arn = "arn:aws:rds:us-east-1:123456789012:db:finops-us"
    store.put_new({**record_key(us_arn, c.WASTE_RDS_IDLE), "resource_type": "rds-instance",
                   "region": US, "status": c.DETECTED, "first_seen": iso(utc_now()),
                   "last_seen": iso(utc_now()), "consecutive_hits": 1})
    real = app.describe_region

    def blocked(region):
        if region == US:
            raise PermissionError("explicit deny on test copy of the role")
        return real(region)
    monkeypatch.setattr(app, "describe_region", blocked)
    summary = app.run(settings(SCAN_REGIONS=f"{SG},{US}"), store, log, now=later())
    assert US in summary["regions_failed"]
    assert store.get(us_arn, c.WASTE_RDS_IDLE)["status"] == c.DETECTED


def test_running_db_without_metrics_is_unknown(store, log):
    arn = create_db()
    summary = app.run(settings(), store, log, now=later())
    assert summary["results"] == {c.UNKNOWN: 1}
    assert store.get(arn, c.WASTE_RDS_IDLE) is None


def test_excluded_db_recorded_as_excluded(store, log):
    arn = create_db(tags={"finops-exclude": "true"})
    now = later()
    put_rds("finops-s4", 0, 1.0, now)
    app.run(settings(), store, log, now=now)
    assert store.get(arn, c.WASTE_RDS_IDLE)["status"] == c.EXCLUDED


def test_handler_reads_environment(store, monkeypatch):
    monkeypatch.setenv("PROFILE", "TEST")
    monkeypatch.setenv("SCAN_REGIONS", SG)
    monkeypatch.setenv("STATE_TABLE_NAME", store.table.name)
    out = app.handler({}, None)
    assert out["profile"] == "TEST" and out["errors"] == 0
