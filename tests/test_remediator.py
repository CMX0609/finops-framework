"""finops-remediator, Step 3.4 DRY_RUN (Plan 6.0_Final Phase 3 unit tests, pytest + moto)."""
import datetime as dt
import json
from types import SimpleNamespace

import boto3
import pytest

from finops_common import constants as c
from finops_common.settings import load_settings
from finops_common.state import StateStore, iso, record_key, to_dynamo
from remediator import app

SG = "ap-southeast-1"
ACCOUNT = "123456789012"
T0 = dt.datetime(2026, 11, 25, 2, 15, tzinfo=dt.timezone.utc)
VOL = f"arn:aws:ec2:{SG}:{ACCOUNT}:volume/vol-0aaa"
INST = f"arn:aws:ec2:{SG}:{ACCOUNT}:instance/i-0bbb"
AUDIT, REPORTS = "finops-audit-test", "finops-reports-test"


def settings(**env):
    return load_settings({"AWS_REGION": SG, "PROFILE": "TEST", **env})


@pytest.fixture
def store(state_table, log):
    return StateStore(state_table.name, log)


@pytest.fixture
def infra(aws):
    """Alerts topic with an SQS queue subscribed (to read the digest), and both buckets."""
    sns = boto3.client("sns", region_name=SG)
    sqs = boto3.client("sqs", region_name=SG)
    s3 = boto3.client("s3", region_name=SG)
    topic = sns.create_topic(Name="finops-alerts")["TopicArn"]
    q_url = sqs.create_queue(QueueName="digest")["QueueUrl"]
    q_arn = sqs.get_queue_attributes(QueueUrl=q_url, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
    sns.subscribe(TopicArn=topic, Protocol="sqs", Endpoint=q_arn)
    for b in (AUDIT, REPORTS):
        s3.create_bucket(Bucket=b, CreateBucketConfiguration={"LocationConstraint": SG})
    env = app.Env({"ALERTS_TOPIC_ARN": topic, "AUDIT_BUCKET": AUDIT, "REPORTS_BUCKET": REPORTS})
    return SimpleNamespace(sns=sns, sqs=sqs, s3=s3, topic=topic, q_url=q_url, env=env)


def digests(infra):
    msgs = infra.sqs.receive_message(QueueUrl=infra.q_url, MaxNumberOfMessages=10).get("Messages", [])
    return [json.loads(m["Body"]) for m in msgs]


def put(table, arn, waste, status=c.DETECTED, **attrs):
    item = {**record_key(arn, waste), "status": status, "region": SG,
            "resource_type": c.RESOURCE_EBS_VOLUME if "volume" in arn else c.RESOURCE_EC2_INSTANCE,
            "first_seen": iso(T0), "last_seen": iso(T0), "consecutive_hits": 1, "failure_count": 0,
            **attrs}
    table.put_item(Item=to_dynamo(item))
    return item


def run(store, log, infra, s=None, now=T0, run_id="run1"):
    return app.ScheduledRun(s or settings(), store, log, infra.env, sns=infra.sns, s3=infra.s3,
                            now=now, run_id=run_id).execute()


def objects(infra, bucket, prefix):
    resp = infra.s3.list_objects_v2(Bucket=bucket, Prefix=prefix)
    return [o["Key"] for o in resp.get("Contents", [])]


def read(infra, bucket, key):
    return infra.s3.get_object(Bucket=bucket, Key=key)["Body"].read().decode()


# ----------------------------------------------------------- helpers ----

@pytest.mark.parametrize("arn, rid", [
    (VOL, "vol-0aaa"), (INST, "i-0bbb"),
    (f"arn:aws:rds:{SG}:{ACCOUNT}:db:finops-s4", "finops-s4"),
    (f"arn:aws:ec2:{SG}:{ACCOUNT}:elastic-ip/eipalloc-1", "eipalloc-1"),
])
def test_resource_id(arn, rid):
    assert app.resource_id(arn) == rid


def test_monthly_cost_uses_untagged_cost_for_tag_findings():
    assert app.monthly_cost({"waste_type": c.WASTE_EBS_UNATTACHED, "est_daily_cost_usd": 0.003156}) \
        == pytest.approx(0.096, abs=1e-4)
    assert app.monthly_cost({"waste_type": c.WASTE_UNTAGGED, "est_daily_cost_usd": 0,
                             "untagged_daily_cost_usd": 0.003156}) == pytest.approx(0.096, abs=1e-4)
    assert app.monthly_cost({"waste_type": c.WASTE_EC2_IDLE}) is None


# ------------------------------------------------------------ DRY_RUN ----

def test_dry_run_digest_once_then_not_again(store, state_table, log, infra):
    """M3: a DRY_RUN finding reaches the digest, and is not alerted again on the next run."""
    put(state_table, VOL, c.WASTE_EBS_UNATTACHED, est_daily_cost_usd=0.003156)
    put(state_table, INST, c.WASTE_EC2_IDLE, storage_class=c.STORAGE_EBS, est_daily_cost_usd=0.3168)

    first = run(store, log, infra)
    assert first["alerted"] == 2 and first["claimed"] == 0 and first["acted"] == 0
    [msg] = digests(infra)
    assert msg["Subject"] == "[finops] 2 new findings - DRY_RUN (LAB)"
    body = msg["Message"]
    assert "vol-0aaa  [ebs-unattached]  ap-southeast-1" in body
    assert "would snapshot-and-delete (no action in DRY_RUN)" in body
    assert "would stop (no action in DRY_RUN)" in body
    assert "USD 0.10" in body and "USD 9.64" in body

    second = run(store, log, infra, now=T0 + dt.timedelta(hours=1), run_id="run2")
    assert second["alerted"] == 0
    assert digests(infra) == []
    # nothing was acted on: both records still DETECTED, with alerted_at from the first run
    for arn, waste in [(VOL, c.WASTE_EBS_UNATTACHED), (INST, c.WASTE_EC2_IDLE)]:
        rec = store.get(arn, waste)
        assert (rec["status"], rec["alerted_at"]) == (c.DETECTED, iso(T0))


def test_finding_that_comes_back_is_alerted_again(store, state_table, log, infra):
    """M3: reattached -> RESOLVED -> detached again (scanner clears alerted_at) -> new digest."""
    put(state_table, VOL, c.WASTE_EBS_UNATTACHED)
    run(store, log, infra)
    assert len(digests(infra)) == 1
    # What the scanner does on RESOLVED -> DETECTED (state.decide: clear_alerted)
    store.transition(VOL, c.WASTE_EBS_UNATTACHED, c.DETECTED, c.RESOLVED, actor="scanner")
    store.transition(VOL, c.WASTE_EBS_UNATTACHED, c.RESOLVED, c.DETECTED, actor="scanner",
                     remove_attrs=["alerted_at"])
    assert run(store, log, infra, now=T0 + dt.timedelta(hours=2), run_id="run2")["alerted"] == 1
    assert len(digests(infra)) == 1


def test_two_runs_at_once_alert_each_finding_once(store, state_table, log, infra, monkeypatch):
    """M3: run B read the DETECTED list before run A marked it; B loses every conditional write."""
    put(state_table, VOL, c.WASTE_EBS_UNATTACHED)
    put(state_table, INST, c.WASTE_EC2_IDLE)
    stale = store.query_status(c.DETECTED)          # what run B read
    assert run(store, log, infra)["alerted"] == 2

    real_query = store.query_status
    monkeypatch.setattr(store, "query_status",
                        lambda status, **kw: stale if status == c.DETECTED else real_query(status, **kw))
    assert run(store, log, infra, run_id="runB")["alerted"] == 0
    assert len(digests(infra)) == 1


def test_no_digest_when_nothing_new(store, log, infra):
    assert run(store, log, infra)["alerted"] == 0
    assert digests(infra) == []


def test_every_run_writes_a_findings_file_even_when_empty(store, log, infra):
    """M3: each scheduled run leaves a file under findings/."""
    summary = run(store, log, infra)
    assert summary["findings_key"].startswith("findings/year=2026/month=11/day=25/run-20261125T021500Z-run1")
    assert objects(infra, REPORTS, "findings/") == [summary["findings_key"]]
    assert read(infra, REPORTS, summary["findings_key"]) == ""


def test_findings_lines_and_audit_records(store, state_table, log, infra):
    put(state_table, VOL, c.WASTE_EBS_UNATTACHED, est_daily_cost_usd=0.003156)
    summary = run(store, log, infra)
    [line] = [json.loads(x) for x in read(infra, REPORTS, summary["findings_key"]).splitlines()]
    assert line["resource_id"] == "vol-0aaa" and line["waste_type"] == "ebs-unattached"
    assert (line["status_before"], line["status_after"]) == ("DETECTED", "DETECTED")
    assert (line["action"], line["planned_action"], line["gate"]) == ("alert-only", "snapshot-and-delete", "none")
    assert line["mode"] == "DRY_RUN" and line["est_monthly_saving_usd"] == 0.0
    assert line["est_monthly_cost_usd"] == pytest.approx(0.096, abs=1e-4)

    [key] = objects(infra, AUDIT, "remediation-audit/year=2026/month=11/day=25/")
    audit = json.loads(read(infra, AUDIT, key))
    assert audit["actor"] == "finops-remediator" and audit["trigger"] == "schedule"
    assert audit["safety_profile"] == "LAB" and audit["live_recheck"] is None
    assert audit["before"] == {"status": "DETECTED"} and audit["snapshot_id"] is None
    assert key.endswith("-vol-0aaa-ebs-unattached.json")


def test_publish_failure_undoes_alerted_at_and_fails_the_run(store, state_table, log, infra, monkeypatch):
    put(state_table, VOL, c.WASTE_EBS_UNATTACHED)

    def boom(**_kw):
        raise RuntimeError("SNS down")

    monkeypatch.setattr(infra.sns, "publish", boom)
    with pytest.raises(RuntimeError):
        run(store, log, infra)
    assert "alerted_at" not in store.get(VOL, c.WASTE_EBS_UNATTACHED)


def test_dry_run_never_claims_even_when_due(store, state_table, log, infra):
    put(state_table, INST, c.WASTE_UNTAGGED, first_seen=iso(T0 - dt.timedelta(days=30)))
    run(store, log, infra, now=T0)
    assert store.get(INST, c.WASTE_UNTAGGED)["status"] == c.DETECTED


def test_excluded_and_resolved_records_are_not_alerted(store, state_table, log, infra):
    put(state_table, VOL, c.WASTE_EBS_UNATTACHED, status=c.EXCLUDED)
    put(state_table, INST, c.WASTE_EC2_IDLE, status=c.RESOLVED)
    assert run(store, log, infra)["alerted"] == 0


def test_sweep_runs_first_and_is_recorded(store, state_table, log, infra):
    """M3: a record left IN_PROGRESS by a forced timeout returns to DETECTED after 15 minutes."""
    put(state_table, VOL, c.WASTE_EBS_UNATTACHED, status=c.IN_PROGRESS,
        claimed_at=iso(T0 - dt.timedelta(minutes=15)), alerted_at=iso(T0 - dt.timedelta(hours=1)))
    summary = run(store, log, infra)
    assert summary["sweep"]["lease_expired"] == 1
    assert store.get(VOL, c.WASTE_EBS_UNATTACHED)["status"] == c.DETECTED
    [line] = [json.loads(x) for x in read(infra, REPORTS, summary["findings_key"]).splitlines()]
    assert (line["status_before"], line["status_after"], line["action"]) == ("IN_PROGRESS", "DETECTED", "sweep-reset")
    assert summary["alerted"] == 0     # already alerted in this appearance


@pytest.mark.parametrize("mode", ["APPROVAL", "ACTIVE"])
def test_approval_and_active_alert_then_claim_tag_findings_at_once(store, state_table, log, infra, mode):
    """Step 3.6: tagging is gate auto in APPROVAL and ACTIVE. The instance doesn't
    exist in moto, so the live re-check is CLEAR and nothing is written to it."""
    put(state_table, INST, c.WASTE_UNTAGGED)
    summary = run(store, log, infra, s=settings(MODE=mode))
    assert summary["alerted"] == 1 and summary["claimed"] == 1 and summary["resolved"] == 1
    assert store.get(INST, c.WASTE_UNTAGGED)["status"] == c.RESOLVED
    [msg] = digests(infra)
    assert f"- {mode} (LAB)" in msg["Subject"]
    assert "tag (automatic, after a live re-check)" in msg["Message"]


def test_production_digest_says_alert_only_once(store, state_table, log, infra):
    """Open issue 18: under PRODUCTION the plan for a loose volume is itself
    alert-only, so the digest says "alert only", not "alert-only (alert only)"."""
    put(state_table, VOL, c.WASTE_EBS_UNATTACHED, est_daily_cost_usd=0.003156)
    summary = run(store, log, infra, s=settings(MODE="APPROVAL", SAFETY_PROFILE="PRODUCTION"))
    assert summary["alerted"] == 1 and summary["claimed"] == 0
    [msg] = digests(infra)
    assert "   Action that would follow: alert only\n" in msg["Message"]
    assert "alert-only (alert only)" not in msg["Message"]
