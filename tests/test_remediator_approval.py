"""finops-remediator APPROVAL path and decision runs (Step 3.5b, pytest + moto; re-check stubbed)."""
import datetime as dt
import json
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import boto3
import pytest

from finops_common import constants as c
from finops_common import tokens
from finops_common.approvals import ApprovalStore
from finops_common.settings import load_settings
from finops_common.state import StateStore, iso, record_key, to_dynamo
from remediator import app
from remediator.recheck import Recheck

SG = "ap-southeast-1"
ACCOUNT = "123456789012"
T0 = dt.datetime(2026, 11, 25, 3, 15, tzinfo=dt.timezone.utc)
H = dt.timedelta(hours=1)
VOL = f"arn:aws:ec2:{SG}:{ACCOUNT}:volume/vol-0aaa"
EIP = f"arn:aws:ec2:{SG}:{ACCOUNT}:elastic-ip/eipalloc-0bbb"
KEY = "k" * 64
URL = "https://abc123.lambda-url.ap-southeast-1.on.aws/"
TEST_TAGS = {"finops-test": "true"}


def settings(mode="APPROVAL", **env):
    return load_settings({"AWS_REGION": SG, "PROFILE": "TEST", "MODE": mode, **env})


@pytest.fixture
def infra(aws, state_table, approvals_table, log):
    sns = boto3.client("sns", region_name=SG)
    sqs = boto3.client("sqs", region_name=SG)
    s3 = boto3.client("s3", region_name=SG)
    topics, queues = {}, {}
    for name in ("finops-alerts", "finops-approvals"):
        topics[name] = sns.create_topic(Name=name)["TopicArn"]
        url = sqs.create_queue(QueueName=name)["QueueUrl"]
        arn = sqs.get_queue_attributes(QueueUrl=url, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
        sns.subscribe(TopicArn=topics[name], Protocol="sqs", Endpoint=arn)
        queues[name] = url
    for b in ("audit", "reports"):
        s3.create_bucket(Bucket=b, CreateBucketConfiguration={"LocationConstraint": SG})
    env = app.Env({"ALERTS_TOPIC_ARN": topics["finops-alerts"], "AUDIT_BUCKET": "audit",
                   "REPORTS_BUCKET": "reports", "APPROVALS_TOPIC_ARN": topics["finops-approvals"],
                   "APPROVALS_TABLE": approvals_table.name, "APPROVAL_URL": URL})
    return SimpleNamespace(sns=sns, sqs=sqs, s3=s3, env=env, queues=queues,
                           store=StateStore(state_table.name, log),
                           approvals=ApprovalStore(approvals_table.name, log),
                           table=state_table, approvals_table=approvals_table, log=log)


@pytest.fixture
def live(monkeypatch):
    """Stub the live re-check: set live.result = Recheck(...) (default MATCH, test-tagged)."""
    class Stub:
        result = Recheck(c.MATCH, "volume still available (unattached)", dict(TEST_TAGS), {"state": "available"})
        calls = 0

        def __call__(self, record, settings, now):
            self.calls += 1
            return self.result
    stub = Stub()
    monkeypatch.setattr(app.live, "recheck", stub)
    return stub


def put(infra, arn=VOL, waste=c.WASTE_EBS_UNATTACHED, status=c.DETECTED, first_seen=T0 - 2 * H, **attrs):
    item = {**record_key(arn, waste), "status": status, "region": SG,
            "resource_type": c.RESOURCE_EBS_VOLUME if "volume" in arn else c.RESOURCE_EIP,
            "first_seen": iso(first_seen), "last_seen": iso(first_seen), "consecutive_hits": 1,
            "failure_count": 0, "alerted_at": iso(first_seen), "est_daily_cost_usd": 0.003156, **attrs}
    infra.table.put_item(Item=to_dynamo(item))
    return item


def scheduled(infra, s=None, now=T0, run_id="run1"):
    return app.ScheduledRun(s or settings(), infra.store, infra.log, infra.env, sns=infra.sns, s3=infra.s3,
                            approvals=infra.approvals, key=KEY, now=now, run_id=run_id).execute()


def decide(infra, token, decision, s=None, now=T0 + dt.timedelta(minutes=5), consume=True):
    if consume:
        infra.approvals.consume(token, now=now)
    return app.DecisionRun(s or settings(), infra.store, infra.log, infra.env, sns=infra.sns, s3=infra.s3,
                           approvals=infra.approvals, key=KEY, now=now, run_id="dec1").handle(token, decision)


def emails(infra, topic="finops-approvals"):
    msgs = infra.sqs.receive_message(QueueUrl=infra.queues[topic], MaxNumberOfMessages=10).get("Messages", [])
    return [json.loads(m["Body"]) for m in msgs]


def rec(infra, arn=VOL, waste=c.WASTE_EBS_UNATTACHED):
    return infra.store.get(arn, waste)


def audits(infra):
    keys = [o["Key"] for o in infra.s3.list_objects_v2(Bucket="audit").get("Contents", [])]
    return [json.loads(infra.s3.get_object(Bucket="audit", Key=k)["Body"].read()) for k in sorted(keys)]


def requested_token(infra):
    return rec(infra)["approval_token"]


# --------------------------------------------------------- request path ----

def test_due_volume_gets_one_signed_approval_request(infra, live):
    put(infra)
    summary = scheduled(infra)
    assert (summary["claimed"], summary["requested"]) == (1, 1)
    r = rec(infra)
    assert r["status"] == c.PENDING_APPROVAL and "claimed_at" not in r
    assert r["approval_expires_at"] == iso(T0 + H)                      # TEST: 1 h (D8)
    token = r["approval_token"]
    req = infra.approvals.get(token)
    assert req["used"] is False and req["action"] == "snapshot-and-delete"
    assert req["resource_arn"] == VOL and req["waste_type"] == "ebs-unattached"

    [mail] = emails(infra)
    assert mail["Subject"] == "[finops] Approval needed: snapshot-and-delete vol-0aaa"
    link = next(line for line in mail["Message"].splitlines() if line.startswith("https://"))
    q = parse_qs(urlparse(link).query)
    assert link.startswith(URL) and q["t"] == [token]
    assert tokens.verify(KEY, token, q["s"][0])
    assert emails(infra, "finops-alerts") == []                         # already alerted

    [audit] = audits(infra)
    assert audit["action"] == "approval-requested" and audit["live_recheck"]["result"] == "MATCH"
    assert audit["after"] == {"status": "PENDING_APPROVAL"}


def test_dry_run_never_requests(infra, live):
    put(infra)
    assert scheduled(infra, s=settings("DRY_RUN"))["claimed"] == 0
    assert live.calls == 0 and emails(infra) == []


def test_volume_inside_grace_is_not_claimed(infra, live):
    put(infra, first_seen=T0 - dt.timedelta(minutes=30))               # TEST grace is 1 h
    assert scheduled(infra)["claimed"] == 0
    assert rec(infra)["status"] == c.DETECTED


def test_recheck_clear_resolves_without_request(infra, live):
    put(infra)
    live.result = Recheck(c.CLEAR, "volume in-use")
    summary = scheduled(infra)
    assert summary["resolved"] == 1 and emails(infra) == []
    r = rec(infra)
    assert r["status"] == c.RESOLVED and r["consecutive_hits"] == 0 and "claimed_at" not in r


def test_recheck_unknown_leaves_record_detected_and_untouched(infra, live):
    """M3: a re-check that returns UNKNOWN leaves the resource untouched and the record DETECTED."""
    put(infra)
    live.result = Recheck(c.UNKNOWN, "missing metric data (0 of 12 periods)")
    summary = scheduled(infra)
    assert summary["unknown"] == 1 and emails(infra) == []
    r = rec(infra)
    assert r["status"] == c.DETECTED and "claimed_at" not in r
    assert audits(infra)[0]["action"] == "recheck-unknown"


def test_lab_without_test_tag_becomes_alert_only_and_is_held(infra, live):
    put(infra)
    live.result = Recheck(c.MATCH, "volume still available", {}, {})
    assert scheduled(infra)["held"] == 1
    r = rec(infra)
    assert r["status"] == c.DETECTED and r["hold_until"] == iso(T0 + H)
    assert r["hold_reason"].startswith("LAB")
    assert emails(infra) == []
    assert scheduled(infra, now=T0 + dt.timedelta(minutes=30), run_id="r2")["claimed"] == 0
    assert scheduled(infra, now=T0 + H, run_id="r3")["claimed"] == 1      # looked at again after the hold


def test_dns_referenced_address_is_never_requested(infra, live):
    put(infra, arn=EIP, waste=c.WASTE_EIP_UNASSOCIATED, dns_referenced=False)
    live.result = Recheck(c.MATCH, "no AssociationId", dict(TEST_TAGS), {"dns_referenced": True})
    assert scheduled(infra)["held"] == 1
    assert rec(infra, EIP, c.WASTE_EIP_UNASSOCIATED)["status"] == c.DETECTED
    assert emails(infra) == []


def test_failed_request_gives_the_claim_back_and_fails_the_run(infra, live, monkeypatch):
    put(infra)

    def boom(**_kw):
        raise RuntimeError("SNS down")

    monkeypatch.setattr(infra.sns, "publish", boom)
    with pytest.raises(RuntimeError):
        scheduled(infra)
    r = rec(infra)
    assert r["status"] == c.DETECTED and "approval_token" not in r


# ------------------------------------------------------- sweep and expiry ----

def test_timed_out_link_returns_record_to_detected_then_new_request(infra, live):
    """M3: an approval link that times out leaves the resource untouched; the next sweep resets it."""
    put(infra)
    scheduled(infra)
    old = requested_token(infra)
    emails(infra)
    summary = scheduled(infra, now=T0 + H, run_id="r2")
    assert summary["sweep"]["approval_expired"] == 1
    assert summary["requested"] == 1                       # due again, so a fresh request
    assert requested_token(infra) != old


def test_deleted_token_returns_record_to_detected(infra, live):
    """M3: deleting a token from finops-approvals by hand returns its record to DETECTED."""
    put(infra)
    scheduled(infra)
    infra.approvals_table.delete_item(Key={"token": requested_token(infra)})
    live.result = Recheck(c.UNKNOWN, "stop here")
    summary = scheduled(infra, now=T0 + dt.timedelta(minutes=20), run_id="r2")
    assert summary["sweep"]["token_missing"] == 1
    assert rec(infra)["status"] == c.DETECTED


# ------------------------------------------------------------- decisions ----

def test_reject_sets_rejected_and_holds_new_requests(infra, live):
    """M3: rejecting sets REJECTED, and no new request arrives until rejected_until passes."""
    put(infra)
    scheduled(infra)
    token = requested_token(infra)
    emails(infra)
    out = decide(infra, token, "reject")
    assert out["outcome"] == "rejected"
    r = rec(infra)
    assert r["status"] == c.REJECTED and "approval_token" not in r
    assert r["rejected_until"] == iso(T0 + dt.timedelta(minutes=5) + H)

    assert scheduled(infra, now=T0 + dt.timedelta(minutes=30), run_id="r2")["requested"] == 0
    assert emails(infra) == []
    later = scheduled(infra, now=T0 + dt.timedelta(minutes=5) + H, run_id="r3")
    assert later["sweep"]["rejection_ended"] == 1 and later["requested"] == 1
    assert len(emails(infra)) == 1


def test_approve_after_volume_was_attached_ends_resolved_without_action(infra, live):
    """M3: attaching a volume after its request, then approving, ends RESOLVED with no delete."""
    put(infra)
    scheduled(infra)
    live.result = Recheck(c.CLEAR, "volume in-use", dict(TEST_TAGS))
    out = decide(infra, requested_token(infra), "approve")
    assert out["outcome"] == "approved" and out["resolved"] == 1
    r = rec(infra)
    assert r["status"] == c.RESOLVED and "approval_token" not in r and "claimed_at" not in r
    assert audits(infra)[-1]["action"] == "resolved-on-recheck"
    assert audits(infra)[-1]["trigger"] == "approval-handler"


def test_approve_with_match_on_a_volume_that_is_gone_resolves(infra, live):
    """vol-0aaa doesn't exist in moto: CreateSnapshot says InvalidVolume.NotFound,
    so the waste went away before the action and the record is RESOLVED."""
    put(infra)
    scheduled(infra)
    out = decide(infra, requested_token(infra), "approve")
    assert out["outcome"] == "approved" and out["resolved"] == 1 and out["failed"] == 0
    assert rec(infra)["status"] == c.RESOLVED
    assert audits(infra)[-1]["action"] == "resolved-resource-gone"


def test_decision_with_unconsumed_token_is_refused(infra, live):
    put(infra)
    scheduled(infra)
    out = decide(infra, requested_token(infra), "approve", consume=False)
    assert out["outcome"].startswith("refused") and rec(infra)["status"] == c.PENDING_APPROVAL


def test_decision_for_a_record_no_longer_pending_is_refused(infra, live):
    put(infra)
    scheduled(infra)
    token = requested_token(infra)
    infra.store.transition(VOL, c.WASTE_EBS_UNATTACHED, c.PENDING_APPROVAL, c.DETECTED, actor="sweep",
                           remove_attrs=["approval_token", "approval_expires_at"])
    out = decide(infra, token, "approve")
    assert out["outcome"] == "refused: record no longer waiting on this token"
    assert rec(infra)["status"] == c.DETECTED and live.calls == 1     # only the scheduled re-check


@pytest.mark.parametrize("token, decision", [("nope", "approve"), (None, "approve"), ("x", "delete")])
def test_bad_decisions_are_refused(infra, live, token, decision):
    assert decide(infra, token, decision, consume=False)["outcome"].startswith("refused")


def test_handler_routes_decision_events(infra, live, monkeypatch):
    put(infra)
    scheduled(infra)
    token = requested_token(infra)
    infra.approvals.consume(token, now=T0)
    seen = {}

    class Fake(app.DecisionRun):
        def handle(self, t, d):
            seen.update(t=t, d=d)
            return {}

    monkeypatch.setattr(app, "DecisionRun", Fake)
    monkeypatch.setenv("ALERTS_TOPIC_ARN", "x")
    monkeypatch.setenv("AUDIT_BUCKET", "audit")
    monkeypatch.setenv("REPORTS_BUCKET", "reports")
    app.handler({"source": "approval-handler", "token": token, "decision": "reject"},
                SimpleNamespace(aws_request_id="abc"))
    assert seen == {"t": token, "d": "reject"}
