"""finops-remediator actions and ACTIVE mode (Step 3.6, pytest + moto).

Real moto resources for every write call. The live re-check runs for real for
EBS, EIP and untagged findings; for EC2 and RDS idle it is stubbed, because
moto has no CloudWatch datapoints for a new instance.
"""
import datetime as dt
import json
from types import SimpleNamespace

import boto3
import pytest
from botocore.exceptions import ClientError

from finops_common import constants as c
from finops_common.approvals import ApprovalStore
from finops_common.settings import load_settings
from finops_common.state import StateStore, iso, record_key, to_dynamo
from remediator import actions, app
from remediator.recheck import Recheck
from remediator.recheck import recheck as REAL_RECHECK   # kept before the stub replaces it

SG = "ap-southeast-1"
ACCOUNT = "123456789012"
T0 = dt.datetime(2026, 11, 27, 3, 15, tzinfo=dt.timezone.utc)
H = dt.timedelta(hours=1)
KEY = "k" * 64
URL = "https://abc123.lambda-url.ap-southeast-1.on.aws/"
TEST_TAGS = [{"Key": "finops-test", "Value": "true"}, {"Key": "CostCenter", "Value": "finops-scenarios"}]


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
                           ec2=boto3.client("ec2", region_name=SG), rds=boto3.client("rds", region_name=SG),
                           store=StateStore(state_table.name, log),
                           approvals=ApprovalStore(approvals_table.name, log),
                           table=state_table, log=log)


@pytest.fixture
def live(monkeypatch):
    """Real re-check unless a test sets live.result (used for EC2 and RDS idle)."""
    class Stub:
        result = None
        calls = 0

        def __call__(self, record, s, now):
            self.calls += 1
            return self.result if self.result is not None else REAL_RECHECK(record, s, now)
    stub = Stub()
    monkeypatch.setattr(app.live, "recheck", stub)
    return stub


# ---------------------------------------------------------------- helpers ----

def put(infra, arn, waste, rtype, status=c.DETECTED, first_seen=T0 - 2 * H, **attrs):
    item = {**record_key(arn, waste), "status": status, "region": SG, "resource_type": rtype,
            "first_seen": iso(first_seen), "last_seen": iso(first_seen), "consecutive_hits": 1,
            "failure_count": 0, "alerted_at": iso(first_seen), **attrs}
    infra.table.put_item(Item=to_dynamo(item))
    return item


def volume(infra, tags=TEST_TAGS):
    spec = [{"ResourceType": "volume", "Tags": tags}] if tags else []
    vid = infra.ec2.create_volume(AvailabilityZone=f"{SG}a", Size=1, VolumeType="gp3",
                                  TagSpecifications=spec)["VolumeId"]
    arn = f"arn:aws:ec2:{SG}:{ACCOUNT}:volume/{vid}"
    return vid, arn


def put_volume(infra, tags=TEST_TAGS, **attrs):
    vid, arn = volume(infra, tags)
    put(infra, arn, c.WASTE_EBS_UNATTACHED, c.RESOURCE_EBS_VOLUME, est_daily_cost_usd=0.003156,
        volume_type="gp3", size_gib=1, **attrs)
    return vid, arn


def address(infra, tags=TEST_TAGS):
    a = infra.ec2.allocate_address(Domain="vpc")
    if tags:
        infra.ec2.create_tags(Resources=[a["AllocationId"]], Tags=tags)
    return a["AllocationId"], f"arn:aws:ec2:{SG}:{ACCOUNT}:elastic-ip/{a['AllocationId']}"


def instance(infra, tags=TEST_TAGS):
    kw = {"TagSpecifications": [{"ResourceType": "instance", "Tags": tags}]} if tags else {}
    iid = infra.ec2.run_instances(ImageId="ami-12c6146b", MinCount=1, MaxCount=1,
                                  InstanceType="t3.micro", **kw)["Instances"][0]["InstanceId"]
    return iid, f"arn:aws:ec2:{SG}:{ACCOUNT}:instance/{iid}"


def database(infra, name="finops-s4", tags=TEST_TAGS):
    db = infra.rds.create_db_instance(
        DBInstanceIdentifier=name, DBInstanceClass="db.t4g.micro", Engine="postgres",
        AllocatedStorage=20, StorageType="gp2", MasterUsername="u", MasterUserPassword="passwordpassword",
        CopyTagsToSnapshot=True, Tags=tags or [])["DBInstance"]
    return name, db["DBInstanceArn"]


def scheduled(infra, s=None, now=T0, run_id="run1"):
    return app.ScheduledRun(s or settings(), infra.store, infra.log, infra.env, sns=infra.sns, s3=infra.s3,
                            approvals=infra.approvals, key=KEY, now=now, run_id=run_id).execute()


def approve(infra, arn, waste, s=None, now=T0 + dt.timedelta(minutes=5), decision="approve"):
    token = infra.store.get(arn, waste)["approval_token"]
    infra.approvals.consume(token, now=now)
    return app.DecisionRun(s or settings(), infra.store, infra.log, infra.env, sns=infra.sns, s3=infra.s3,
                           approvals=infra.approvals, key=KEY, now=now, run_id="dec1").handle(token, decision)


def rec(infra, arn, waste):
    return infra.store.get(arn, waste)


def emails(infra, topic):
    msgs = infra.sqs.receive_message(QueueUrl=infra.queues[topic], MaxNumberOfMessages=10).get("Messages", [])
    return [json.loads(m["Body"]) for m in msgs]


def audits(infra):
    keys = sorted(o["Key"] for o in infra.s3.list_objects_v2(Bucket="audit").get("Contents", []))
    return [json.loads(infra.s3.get_object(Bucket="audit", Key=k)["Body"].read()) for k in keys]


def findings(infra):
    out = []
    for o in infra.s3.list_objects_v2(Bucket="reports").get("Contents", []):
        body = infra.s3.get_object(Bucket="reports", Key=o["Key"])["Body"].read().decode()
        out += [json.loads(line) for line in body.splitlines()]
    return out


def volume_exists(infra, vid):
    try:
        return bool(infra.ec2.describe_volumes(VolumeIds=[vid])["Volumes"])
    except ClientError:
        return False


def idle(reason="average CPU 0.20% < 5.0% over 1 h", tags=TEST_TAGS, **facts):
    return Recheck(c.MATCH, reason, {t["Key"]: t["Value"] for t in tags}, facts)


# --------------------------------------------- pure helpers in actions.py ----

def test_snapshot_tags_drop_aws_prefixed_keys():
    tags = {"finops-test": "true", "aws:cloudformation:stack-name": "s", "AWS:x": "y", "Name": "n"}
    assert actions.snapshot_tags(tags) == {"finops-test": "true", "Name": "n"}


def test_final_snapshot_id_is_a_valid_rds_identifier():
    sid = actions.final_snapshot_id("finops-s4", T0)
    assert sid == "finops-final-finops-s4-20261127-031500"
    assert sid[0].isalpha() and "--" not in sid and not sid.endswith("-")


def test_unknown_action_pair_is_a_bug():
    with pytest.raises(ValueError):
        actions.execute(c.ACTION_RELEASE, {"waste_type": c.WASTE_EC2_IDLE}, None, T0, "r")


# ---------------------------------------- EBS: snapshot, then delete (R4) ----

def test_volume_deleted_only_after_snapshot_completed_and_snapshot_tags_filtered(infra, live):
    """M3: the volume is deleted only after its snapshot shows completed, and the
    snapshot carries finops-test=true and no aws: keys."""
    vid, arn = put_volume(infra)
    scheduled(infra)                                               # approval request
    # The live tags include a CloudFormation key, as a stack-made volume would have.
    tags = {"finops-test": "true", "CostCenter": "finops-scenarios", "aws:cloudformation:stack-name": "scn"}
    live.result = Recheck(c.MATCH, "volume still available (unattached)", tags, {"state": "available"})
    out = approve(infra, arn, c.WASTE_EBS_UNATTACHED)
    assert out["outcome"] == "approved" and out["snapshots_started"] == 1
    r = rec(infra, arn, c.WASTE_EBS_UNATTACHED)
    assert r["status"] == c.SNAPSHOT_PENDING and r["snapshot_id"].startswith("snap-") and "claimed_at" in r
    assert volume_exists(infra, vid)                               # not deleted with the snapshot
    snap = infra.ec2.describe_snapshots(SnapshotIds=[r["snapshot_id"]])["Snapshots"][0]
    snap_tags = {t["Key"]: t["Value"] for t in snap["Tags"]}
    assert snap_tags == {"finops-test": "true", "CostCenter": "finops-scenarios"}
    assert snap["VolumeId"] == vid

    live.result = None                                             # real re-check from here
    summary = scheduled(infra, now=T0 + H, run_id="run2")          # step 5
    assert summary["volumes_deleted"] == 1
    assert not volume_exists(infra, vid)
    r = rec(infra, arn, c.WASTE_EBS_UNATTACHED)
    assert r["status"] == c.REMEDIATED and r["action_taken"] == "snapshot-and-delete"
    assert float(r["est_monthly_saving_usd"]) == pytest.approx(0.046)       # 0.096 - 0.050
    assert "claimed_at" not in r
    audit = audits(infra)[-1]
    assert audit["action"] == "volume-deleted" and audit["snapshot_id"] == r["snapshot_id"]
    assert audit["before"]["resource"]["snapshot_state"] == "completed"
    assert audit["after"]["resource"]["snapshot_tags"] == {"finops-test": "true", "CostCenter": "finops-scenarios"}
    assert audit["api_calls"][0]["call"] == "ec2:DeleteVolume" and audit["api_calls"][0]["request_id"]
    line = [f for f in findings(infra) if f["action"] == "volume-deleted"][0]
    assert line["est_monthly_saving_usd"] == pytest.approx(0.046) and line["status_after"] == "REMEDIATED"


def test_snapshot_started_in_a_run_is_not_deleted_in_the_same_run(infra, live):
    vid, arn = put_volume(infra)
    s = settings("ACTIVE", ALLOW_AUTO_DESTRUCTIVE="true")
    first = scheduled(infra, s=s)
    assert first["snapshots_started"] == 1 and first["volumes_deleted"] == 0 and first["requested"] == 0
    assert volume_exists(infra, vid)
    second = scheduled(infra, s=s, now=T0 + H, run_id="run2")
    assert second["volumes_deleted"] == 1 and not volume_exists(infra, vid)


def test_pending_snapshot_waits(infra, live, monkeypatch):
    vid, arn = put_volume(infra)
    scheduled(infra, s=settings("ACTIVE", ALLOW_AUTO_DESTRUCTIVE="true"))
    monkeypatch.setattr(actions, "snapshot_status", lambda region, sid: ("pending", "40%", {}))
    summary = scheduled(infra, s=settings("ACTIVE", ALLOW_AUTO_DESTRUCTIVE="true"), now=T0 + H, run_id="r2")
    assert summary["snapshots_waiting"] == 1 and volume_exists(infra, vid)
    r = rec(infra, arn, c.WASTE_EBS_UNATTACHED)
    assert r["status"] == c.SNAPSHOT_PENDING and r["claimed_at"] == iso(T0 + H)    # claim refreshed


@pytest.mark.parametrize("state", ["error", "missing"])
def test_snapshot_error_marks_failed_with_alert_and_keeps_the_volume(infra, live, monkeypatch, state):
    vid, arn = put_volume(infra)
    scheduled(infra, s=settings("ACTIVE", ALLOW_AUTO_DESTRUCTIVE="true"))
    emails(infra, "finops-alerts")
    monkeypatch.setattr(actions, "snapshot_status", lambda region, sid: (state, None, {}))
    summary = scheduled(infra, s=settings("ACTIVE", ALLOW_AUTO_DESTRUCTIVE="true"), now=T0 + H, run_id="r2")
    assert summary["failed"] == 1 and volume_exists(infra, vid)
    r = rec(infra, arn, c.WASTE_EBS_UNATTACHED)
    assert r["status"] == c.FAILED and r["failure_count"] == 1 and state in r["last_error"]
    [mail] = emails(infra, "finops-alerts")
    assert mail["Subject"].startswith("[finops] Action failed: snapshot-failed vol-")
    assert "one retry" in mail["Message"]


def test_volume_reattached_after_snapshot_resolves_and_keeps_snapshot(infra, live):
    vid, arn = put_volume(infra)
    scheduled(infra, s=settings("ACTIVE", ALLOW_AUTO_DESTRUCTIVE="true"))
    sid = rec(infra, arn, c.WASTE_EBS_UNATTACHED)["snapshot_id"]
    iid, _ = instance(infra)
    infra.ec2.attach_volume(VolumeId=vid, InstanceId=iid, Device="/dev/sdf")
    summary = scheduled(infra, s=settings("ACTIVE", ALLOW_AUTO_DESTRUCTIVE="true"), now=T0 + H, run_id="r2")
    assert summary["resolved"] == 1 and summary["volumes_deleted"] == 0
    assert rec(infra, arn, c.WASTE_EBS_UNATTACHED)["status"] == c.RESOLVED
    assert volume_exists(infra, vid)
    assert infra.ec2.describe_snapshots(SnapshotIds=[sid])["Snapshots"]                 # kept


def test_dry_run_never_finishes_a_pending_delete(infra, live):
    vid, arn = put_volume(infra)
    scheduled(infra, s=settings("ACTIVE", ALLOW_AUTO_DESTRUCTIVE="true"))
    scheduled(infra, s=settings("DRY_RUN"), now=T0 + H, run_id="r2")
    assert volume_exists(infra, vid)
    assert rec(infra, arn, c.WASTE_EBS_UNATTACHED)["status"] == c.SNAPSHOT_PENDING


def test_exclusion_added_after_snapshot_ends_without_delete(infra, live):
    vid, arn = put_volume(infra)
    scheduled(infra, s=settings("ACTIVE", ALLOW_AUTO_DESTRUCTIVE="true"))
    infra.ec2.create_tags(Resources=[vid], Tags=[{"Key": "finops-exclude", "Value": "true"}])
    scheduled(infra, s=settings("ACTIVE", ALLOW_AUTO_DESTRUCTIVE="true"), now=T0 + H, run_id="r2")
    assert volume_exists(infra, vid)
    r = rec(infra, arn, c.WASTE_EBS_UNATTACHED)
    assert r["status"] == c.RESOLVED and audits(infra)[-1]["action"] == "resolved-excluded-snapshot-kept"


def test_two_runs_finishing_the_same_snapshot_delete_once(infra, live, monkeypatch):
    vid, arn = put_volume(infra)
    s = settings("ACTIVE", ALLOW_AUTO_DESTRUCTIVE="true")
    scheduled(infra, s=s)
    stale = infra.store.query_status(c.SNAPSHOT_PENDING)                # what run B read
    assert scheduled(infra, s=s, now=T0 + H, run_id="rA")["volumes_deleted"] == 1
    real = infra.store.query_status
    monkeypatch.setattr(infra.store, "query_status",
                        lambda status, **kw: stale if status == c.SNAPSHOT_PENDING else real(status, **kw))
    assert scheduled(infra, s=s, now=T0 + H, run_id="rB")["volumes_deleted"] == 0


# ------------------------------------------------- ACTIVE and the gates (R3) ----

def test_active_without_auto_destructive_still_requests_approval_for_volume_and_eip(infra, live):
    """M3: ACTIVE with AllowAutoDestructive=false still sends an approval request
    for the loose volume and the Elastic IP."""
    vid, varn = put_volume(infra)
    alloc, earn = address(infra)
    put(infra, earn, c.WASTE_EIP_UNASSOCIATED, c.RESOURCE_EIP, est_daily_cost_usd=0.12, dns_referenced=False)
    summary = scheduled(infra, s=settings("ACTIVE"))
    assert summary["requested"] == 2 and summary["acted"] == 0
    assert rec(infra, varn, c.WASTE_EBS_UNATTACHED)["status"] == c.PENDING_APPROVAL
    assert rec(infra, earn, c.WASTE_EIP_UNASSOCIATED)["status"] == c.PENDING_APPROVAL
    subjects = sorted(m["Subject"] for m in emails(infra, "finops-approvals"))
    assert subjects == [f"[finops] Approval needed: release {alloc}",
                        f"[finops] Approval needed: snapshot-and-delete {vid}"]
    assert volume_exists(infra, vid)
    assert infra.ec2.describe_addresses(AllocationIds=[alloc])["Addresses"]


def test_eip_released_after_approval(infra, live):
    alloc, arn = address(infra)
    put(infra, arn, c.WASTE_EIP_UNASSOCIATED, c.RESOURCE_EIP, est_daily_cost_usd=0.12, dns_referenced=False)
    scheduled(infra)
    out = approve(infra, arn, c.WASTE_EIP_UNASSOCIATED)
    assert out["acted"] == 1
    with pytest.raises(ClientError):
        infra.ec2.describe_addresses(AllocationIds=[alloc])
    r = rec(infra, arn, c.WASTE_EIP_UNASSOCIATED)
    assert r["status"] == c.REMEDIATED and float(r["est_monthly_saving_usd"]) == pytest.approx(3.65)
    audit = audits(infra)[-1]
    assert audit["action"] == "released" and audit["api_calls"][0]["call"] == "ec2:ReleaseAddress"
    assert audit["live_recheck"]["dns_referenced"] is False


def test_dns_reference_found_at_action_time_refuses_release(infra, live):
    alloc, arn = address(infra)
    put(infra, arn, c.WASTE_EIP_UNASSOCIATED, c.RESOURCE_EIP, dns_referenced=False)
    rc = Recheck(c.MATCH, "no AssociationId", {"finops-test": "true"}, {"dns_referenced": True})
    out = actions.execute(c.ACTION_RELEASE, rec(infra, arn, c.WASTE_EIP_UNASSOCIATED), rc, T0, "r")
    assert out.status == c.DETECTED and out.action == "refused"
    assert infra.ec2.describe_addresses(AllocationIds=[alloc])["Addresses"]


def test_active_stops_idle_ebs_backed_instance(infra, live):
    iid, arn = instance(infra)
    put(infra, arn, c.WASTE_EC2_IDLE, c.RESOURCE_EC2_INSTANCE, storage_class=c.STORAGE_EBS,
        instance_type="t3.micro", est_daily_cost_usd=0.3168)
    live.result = idle(state="running")
    summary = scheduled(infra, s=settings("ACTIVE"))
    assert summary["acted"] == 1 and summary["requested"] == 0
    state = infra.ec2.describe_instances(InstanceIds=[iid])["Reservations"][0]["Instances"][0]["State"]["Name"]
    assert state in ("stopping", "stopped")
    r = rec(infra, arn, c.WASTE_EC2_IDLE)
    assert r["status"] == c.REMEDIATED and r["action_taken"] == "stop"
    assert float(r["est_monthly_saving_usd"]) == pytest.approx(9.636, abs=0.01)
    audit = audits(infra)[-1]
    assert audit["before"]["resource"] == {"state": "running"}
    assert audit["after"]["resource"]["previous_state"] == "running"


def test_approval_mode_stops_instance_only_after_approval(infra, live):
    iid, arn = instance(infra)
    put(infra, arn, c.WASTE_EC2_IDLE, c.RESOURCE_EC2_INSTANCE, storage_class=c.STORAGE_EBS,
        est_daily_cost_usd=0.3168)
    live.result = idle()
    assert scheduled(infra)["requested"] == 1
    state = infra.ec2.describe_instances(InstanceIds=[iid])["Reservations"][0]["Instances"][0]["State"]["Name"]
    assert state == "running"
    assert approve(infra, arn, c.WASTE_EC2_IDLE)["acted"] == 1
    assert rec(infra, arn, c.WASTE_EC2_IDLE)["status"] == c.REMEDIATED


def test_local_nvme_stop_needs_approval_even_in_active(infra, live):
    iid, arn = instance(infra)
    put(infra, arn, c.WASTE_EC2_IDLE, c.RESOURCE_EC2_INSTANCE, storage_class=c.STORAGE_LOCAL_NVME)
    live.result = idle()
    summary = scheduled(infra, s=settings("ACTIVE", ALLOW_AUTO_DESTRUCTIVE="true"))
    assert summary["requested"] == 1 and summary["acted"] == 0
    [mail] = emails(infra, "finops-approvals")
    assert "erases its local NVMe" in mail["Message"]


def test_instance_store_root_is_never_stopped(infra, live):
    iid, arn = instance(infra)
    put(infra, arn, c.WASTE_EC2_IDLE, c.RESOURCE_EC2_INSTANCE, storage_class=c.STORAGE_INSTANCE_STORE)
    live.result = idle()
    summary = scheduled(infra, s=settings("ACTIVE", ALLOW_AUTO_DESTRUCTIVE="true"))
    assert summary["claimed"] == 0 and live.calls == 0
    # and the executor refuses even if called directly (hard-coded)
    out = actions.execute(c.ACTION_STOP, rec(infra, arn, c.WASTE_EC2_IDLE), idle(), T0, "r")
    assert out.status == c.DETECTED and out.action == "refused"
    state = infra.ec2.describe_instances(InstanceIds=[iid])["Reservations"][0]["Instances"][0]["State"]["Name"]
    assert state == "running"


def test_excluded_resource_is_never_touched_in_active(infra, live):
    """M3: a finops-exclude=true resource is never touched, even in ACTIVE."""
    vid, arn = put_volume(infra, tags=TEST_TAGS + [{"Key": "finops-exclude", "Value": "true"}])
    summary = scheduled(infra, s=settings("ACTIVE", ALLOW_AUTO_DESTRUCTIVE="true"))
    assert summary["unknown"] == 1 and summary["acted"] == 0
    assert volume_exists(infra, vid)
    assert not infra.ec2.describe_snapshots(Filters=[{"Name": "volume-id", "Values": [vid]}])["Snapshots"]
    assert rec(infra, arn, c.WASTE_EBS_UNATTACHED)["status"] == c.DETECTED


def test_production_volume_and_rds_escalation_are_alert_only_with_no_delete_attempt(infra, live, monkeypatch):
    """M3: under PRODUCTION the loose volume and the RDS escalation end alert-only,
    and the audit records show no delete attempt."""
    called = []
    monkeypatch.setattr(actions, "execute", lambda *a, **k: called.append(a) or None)
    vid, varn = put_volume(infra)
    name, darn = database(infra)
    put(infra, darn, c.WASTE_RDS_IDLE, c.RESOURCE_RDS_INSTANCE, stop_cycles=1)
    live.result = None
    s = settings("ACTIVE", SAFETY_PROFILE="PRODUCTION", ALLOW_AUTO_DESTRUCTIVE="true", RDS_ESCALATE_AFTER_STOPS="1")
    summary = scheduled(infra, s=s)
    assert summary["claimed"] == 0 and summary["requested"] == 0 and called == []
    assert volume_exists(infra, vid)
    assert infra.rds.describe_db_instances(DBInstanceIdentifier=name)["DBInstances"][0]["DBInstanceStatus"] == "available"
    for line in findings(infra):
        assert line["action"] == "alert-only" and line["planned_action"] == "alert-only"
    for audit in audits(infra):
        assert audit["api_calls"] == [] and "PRODUCTION" in audit["note"]


# ----------------------------------------------------------- tagging (R8) ----

@pytest.mark.parametrize("kind", ["instance", "volume", "eip", "rds"])
def test_missing_cost_center_is_tagged_at_once_in_approval(infra, live, kind):
    no_cc = [{"Key": "finops-test", "Value": "true"}]
    if kind == "instance":
        ident, arn = instance(infra, tags=no_cc)
        rtype = c.RESOURCE_EC2_INSTANCE
    elif kind == "volume":
        ident, arn = volume(infra, tags=no_cc)
        rtype = c.RESOURCE_EBS_VOLUME
    elif kind == "eip":
        ident, arn = address(infra, tags=no_cc)
        rtype = c.RESOURCE_EIP
    else:
        ident, arn = database(infra, tags=no_cc)
        rtype = c.RESOURCE_RDS_INSTANCE
    put(infra, arn, c.WASTE_UNTAGGED, rtype, est_daily_cost_usd=0.0, untagged_daily_cost_usd=0.3168)
    summary = scheduled(infra)
    assert summary["claimed"] == 1 and summary["acted"] == 1 and summary["requested"] == 0
    if kind == "rds":
        tags = infra.rds.list_tags_for_resource(ResourceName=arn)["TagList"]
    else:
        tags = infra.ec2.describe_tags(Filters=[{"Name": "resource-id", "Values": [ident]}])["Tags"]
    assert {"Key": "CostCenter", "Value": "unassigned"} in [{"Key": t["Key"], "Value": t["Value"]} for t in tags]
    r = rec(infra, arn, c.WASTE_UNTAGGED)
    assert r["status"] == c.REMEDIATED and float(r["est_monthly_saving_usd"]) == 0.0
    call = audits(infra)[-1]["api_calls"][0]["call"]
    assert call == ("rds:AddTagsToResource" if kind == "rds" else "ec2:CreateTags")


def test_tag_already_applied_by_someone_resolves_without_a_write(infra, live):
    ident, arn = instance(infra)                          # TEST_TAGS include CostCenter
    put(infra, arn, c.WASTE_UNTAGGED, c.RESOURCE_EC2_INSTANCE)
    summary = scheduled(infra)
    assert summary["resolved"] == 1 and summary["acted"] == 0


# ---------------------------------------------------------------- RDS ----

def test_active_stops_idle_rds(infra, live):
    name, arn = database(infra)
    put(infra, arn, c.WASTE_RDS_IDLE, c.RESOURCE_RDS_INSTANCE, est_daily_cost_usd=0.6, stop_cycles=0)
    live.result = idle("0 connections, average CPU 1.00% over 1 h", status="available")
    assert scheduled(infra, s=settings("ACTIVE"))["acted"] == 1
    assert infra.rds.describe_db_instances(DBInstanceIdentifier=name)["DBInstances"][0]["DBInstanceStatus"] == "stopped"
    r = rec(infra, arn, c.WASTE_RDS_IDLE)
    assert r["status"] == c.REMEDIATED and audits(infra)[-1]["api_calls"][0]["call"] == "rds:StopDBInstance"


@pytest.mark.parametrize("mode", ["APPROVAL", "ACTIVE"])
def test_rds_escalation_requests_approval_then_deletes_with_final_snapshot(infra, live, mode):
    """M3: with RdsEscalateAfterStops=1, an RDS instance idle again after one stop
    gets a snapshot-and-delete request; approving it leaves a final snapshot
    tagged finops-test=true."""
    name, arn = database(infra)
    put(infra, arn, c.WASTE_RDS_IDLE, c.RESOURCE_RDS_INSTANCE, stop_cycles=1, instance_class="db.t4g.micro",
        engine="postgres", storage_type="gp2", allocated_storage_gib=20, est_daily_cost_usd=0.6)
    live.result = idle("0 connections, average CPU 1.00% over 1 h", status="available")
    s = settings(mode, RDS_ESCALATE_AFTER_STOPS="1", ALLOW_AUTO_DESTRUCTIVE="true")
    summary = scheduled(infra, s=s)
    assert summary["requested"] == 1 and summary["acted"] == 0          # always approval
    [mail] = emails(infra, "finops-approvals")
    assert mail["Subject"] == f"[finops] Approval needed: snapshot-and-delete {name}"
    assert "deleted after a final snapshot" in mail["Message"]

    out = approve(infra, arn, c.WASTE_RDS_IDLE, s=s)
    assert out["acted"] == 1
    r = rec(infra, arn, c.WASTE_RDS_IDLE)
    final = r["snapshot_id"]
    assert r["status"] == c.REMEDIATED and final.startswith(f"finops-final-{name}-")
    snap = infra.rds.describe_db_snapshots(DBSnapshotIdentifier=final)["DBSnapshots"][0]
    assert {"Key": "finops-test", "Value": "true"} in snap["TagList"]
    # 0.025 x 730 + 0.138 x 20 - 0.095 x 20 = 18.25 + 2.76 - 1.90
    assert float(r["est_monthly_saving_usd"]) == pytest.approx(19.11)
    audit = audits(infra)[-1]
    assert audit["action"] == "deleted-with-final-snapshot" and audit["snapshot_id"] == final
    assert audit["api_calls"][0]["call"] == "rds:DeleteDBInstance"


# ---------------------------------------------------------- failures ----

def _deny(monkeypatch, method):
    real_client = actions.client

    def fake(service, region, *a, **k):
        cl = real_client(service, region, *a, **k)

        def boom(**_kw):
            raise ClientError({"Error": {"Code": "UnauthorizedOperation", "Message": "explicit deny"}}, method)
        setattr(cl, method, boom)
        return cl
    monkeypatch.setattr(actions, "client", fake)


def test_action_error_marks_failed_alerts_and_allows_one_retry(infra, live, monkeypatch):
    iid, arn = instance(infra)
    put(infra, arn, c.WASTE_EC2_IDLE, c.RESOURCE_EC2_INSTANCE, storage_class=c.STORAGE_EBS)
    live.result = idle()
    _deny(monkeypatch, "stop_instances")
    summary = scheduled(infra, s=settings("ACTIVE"))
    assert summary["failed"] == 1 and summary["errors"] == 0      # the alert is the notice
    r = rec(infra, arn, c.WASTE_EC2_IDLE)
    assert r["status"] == c.FAILED and r["failure_count"] == 1 and "UnauthorizedOperation" in r["last_error"]
    [mail] = emails(infra, "finops-alerts")
    assert mail["Subject"] == f"[finops] Action failed: stop {iid}" and "one retry" in mail["Message"]
    assert audits(infra)[-1]["error"].startswith("UnauthorizedOperation")

    # What the scanner does on the next MATCH (state.decide: failure_count 1 -> one retry)
    infra.store.transition(arn, c.WASTE_EC2_IDLE, c.FAILED, c.DETECTED, actor="scanner")
    scheduled(infra, s=settings("ACTIVE"), now=T0 + H, run_id="r2")
    r = rec(infra, arn, c.WASTE_EC2_IDLE)
    assert r["status"] == c.FAILED and r["failure_count"] == 2
    [mail] = emails(infra, "finops-alerts")
    assert "reset by hand" in mail["Message"]


def test_long_rds_name_subjects_are_cut_to_99_bytes(infra, live, monkeypatch):
    """Open issue 23: a 63-character RDS identifier (the RDS maximum) makes the
    approval and failure subjects longer than SNS allows. Both are cut to 99
    UTF-8 bytes and end with "…"; the full name stays in the message body."""
    name, arn = database(infra, name="finops-" + "a" * 56)
    assert len(name) == 63
    put(infra, arn, c.WASTE_RDS_IDLE, c.RESOURCE_RDS_INSTANCE, stop_cycles=1, instance_class="db.t4g.micro",
        engine="postgres", storage_type="gp2", allocated_storage_gib=20, est_daily_cost_usd=0.6)
    live.result = idle("0 connections, average CPU 1.00% over 1 h", status="available")
    s = settings("ACTIVE", RDS_ESCALATE_AFTER_STOPS="1")
    scheduled(infra, s=s)
    [mail] = emails(infra, "finops-approvals")
    assert mail["Subject"] == "[finops] Approval needed: snapshot-and-delete finops-" + "a" * 43 + "…"
    assert len(mail["Subject"].encode("utf-8")) == 99
    assert name in mail["Message"]

    _deny(monkeypatch, "delete_db_instance")
    approve(infra, arn, c.WASTE_RDS_IDLE, s=s)
    assert rec(infra, arn, c.WASTE_RDS_IDLE)["status"] == c.FAILED
    [mail] = emails(infra, "finops-alerts")
    assert mail["Subject"] == "[finops] Action failed: snapshot-and-delete finops-" + "a" * 45 + "…"
    assert len(mail["Subject"].encode("utf-8")) == 99
    assert name in mail["Message"]


def test_failed_alert_publish_fails_the_run(infra, live, monkeypatch):
    iid, arn = instance(infra)
    put(infra, arn, c.WASTE_EC2_IDLE, c.RESOURCE_EC2_INSTANCE, storage_class=c.STORAGE_EBS)
    live.result = idle()
    _deny(monkeypatch, "stop_instances")
    real_publish = infra.sns.publish

    def publish(**kw):
        if kw["Subject"].startswith("[finops] Action failed"):
            raise RuntimeError("SNS down")
        return real_publish(**kw)
    monkeypatch.setattr(infra.sns, "publish", publish)
    with pytest.raises(RuntimeError):
        scheduled(infra, s=settings("ACTIVE"))
    assert rec(infra, arn, c.WASTE_EC2_IDLE)["status"] == c.FAILED


def test_resource_gone_at_action_time_resolves(infra, live):
    iid, arn = instance(infra)
    put(infra, arn, c.WASTE_EC2_IDLE, c.RESOURCE_EC2_INSTANCE, storage_class=c.STORAGE_EBS)
    live.result = idle()
    infra.ec2.terminate_instances(InstanceIds=[iid])
    rid_arn = f"arn:aws:ec2:{SG}:{ACCOUNT}:instance/i-0123456789abcdef0"
    put(infra, rid_arn, c.WASTE_EC2_IDLE, c.RESOURCE_EC2_INSTANCE, storage_class=c.STORAGE_EBS)
    scheduled(infra, s=settings("ACTIVE"))
    assert rec(infra, rid_arn, c.WASTE_EC2_IDLE)["status"] == c.RESOLVED


def test_every_action_is_in_the_audit_trail_and_findings(infra, live):
    """M3: every action appears in remediation-audit/ (with its request ID for CloudTrail)."""
    vid, varn = put_volume(infra)
    ident, tarn = volume(infra, tags=[{"Key": "finops-test", "Value": "true"}])
    put(infra, tarn, c.WASTE_UNTAGGED, c.RESOURCE_EBS_VOLUME)
    s = settings("ACTIVE", ALLOW_AUTO_DESTRUCTIVE="true")
    scheduled(infra, s=s)
    scheduled(infra, s=s, now=T0 + H, run_id="run2")
    acted = [a for a in audits(infra) if a["api_calls"]]
    assert sorted(a["action"] for a in acted) == ["snapshot-started", "tagged", "volume-deleted"]
    for a in acted:
        assert a["actor"] == "finops-remediator" and a["mode"] == "ACTIVE" and a["safety_profile"] == "LAB"
        assert a["live_recheck"]["result"] == "MATCH" and a["api_calls"][0]["request_id"]
    keys = [o["Key"] for o in infra.s3.list_objects_v2(Bucket="reports")["Contents"]]
    assert len([k for k in keys if "/run-" in k]) == 2


def test_state_write_lost_after_an_action_fails_the_run(infra, live, monkeypatch):
    """The resource changed but the record no longer shows our claim: the run raises
    so the error alarm fires (state_write_lost_after_action)."""
    iid, arn = instance(infra)
    put(infra, arn, c.WASTE_EC2_IDLE, c.RESOURCE_EC2_INSTANCE, storage_class=c.STORAGE_EBS)

    def swept(record, s, now):
        # the sweep takes the record back while we hold it
        infra.store.transition(arn, c.WASTE_EC2_IDLE, c.IN_PROGRESS, c.DETECTED, actor="sweep",
                               remove_attrs=["claimed_at"])
        return idle()
    monkeypatch.setattr(app.live, "recheck", swept)
    with pytest.raises(RuntimeError):
        scheduled(infra, s=settings("ACTIVE"))
    assert rec(infra, arn, c.WASTE_EC2_IDLE)["status"] == c.DETECTED
