"""The remediator's write actions (Plan 6.0_Final, Phase 3, steps 4 and 5).

Each executor runs one AWS write call for one finding, only after the live
re-check returned MATCH and plan_action() allowed it, and returns an Outcome:
the status the record moves to, what was done, the resource state after, the
API call with its request ID (to find the CloudTrail event), the snapshot ID
and the monthly saving (design document Section 10).

    tag                   ec2:CreateTags or rds:AddTagsToResource, CostCenter=unassigned
    stop (ec2-idle)       ec2:StopInstances. Never on an instance-store root
    stop (rds-idle)       rds:StopDBInstance
    release               ec2:ReleaseAddress. Never when an A record points at it
    snapshot-and-delete   ebs-unattached: ec2:CreateSnapshot now (SNAPSHOT_PENDING),
                          ec2:DeleteVolume on a later run once it shows completed
                          rds-idle (escalation): rds:DeleteDBInstance with a
                          final snapshot (FinalDBSnapshotIdentifier)

Errors: a not-found error means the resource went away before the action
(RESOLVED). Any other AWS error is FAILED. Anything else is a bug and raises,
so the error alarm fires and the sweep returns the claim after 15 minutes.
"""
from dataclasses import dataclass, field

from botocore.exceptions import BotoCoreError, ClientError

from finops_common import constants as c
from finops_common import prices
from finops_common.regions import client
from finops_common.state import iso

NOT_FOUND = {
    "InvalidVolume.NotFound", "InvalidInstanceID.NotFound", "InvalidAllocationID.NotFound",
    "InvalidAddress.NotFound", "DBInstanceNotFound", "DBInstanceNotFoundFault",
    "InvalidSnapshot.NotFound",
}
COST_CENTER_TAG = [{"Key": c.TAG_COST_CENTER, "Value": c.DEFAULT_COST_CENTER}]


@dataclass
class Outcome:
    status: str | None                # REMEDIATED, SNAPSHOT_PENDING, RESOLVED, FAILED, DETECTED
    action: str                       # label for findings/ and remediation-audit/
    note: str = ""
    after: dict = field(default_factory=dict)       # resource state after the call
    api_calls: list = field(default_factory=list)   # [{"call", "request_id"}]
    snapshot_id: str | None = None
    saving: float | None = 0.0        # monthly USD, counted only on REMEDIATED
    set_attrs: dict = field(default_factory=dict)   # extra attributes for the state record
    error: str = ""


def resource_id(arn):
    return arn.rsplit("/", 1)[-1] if "/" in arn else arn.rsplit(":", 1)[-1]


def error_code(err):
    return err.response.get("Error", {}).get("Code", "") if isinstance(err, ClientError) else ""


def _call(name, resp):
    return {"call": name, "request_id": resp.get("ResponseMetadata", {}).get("RequestId")}


def snapshot_tags(tags):
    """The source's tags minus any key starting with aws: (EC2 rejects that prefix)."""
    return {k: v for k, v in (tags or {}).items() if not k.lower().startswith("aws:")}


def final_snapshot_id(db_id, now):
    """RDS final snapshot name: letters, digits and single hyphens, starts with a letter."""
    return f"finops-final-{db_id}-{now:%Y%m%d-%H%M%S}"


# ------------------------------------------------------------ executors ----

def _tag(record, rc, now, run_id):
    arn, region = record["resource_arn"], record["region"]
    if record["resource_type"] == c.RESOURCE_RDS_INSTANCE:
        name = "rds:AddTagsToResource"
        resp = client("rds", region).add_tags_to_resource(ResourceName=arn, Tags=COST_CENTER_TAG)
    else:
        name = "ec2:CreateTags"
        resp = client("ec2", region).create_tags(Resources=[resource_id(arn)], Tags=COST_CENTER_TAG)
    return Outcome(c.REMEDIATED, "tagged", note=f"{c.TAG_COST_CENTER}={c.DEFAULT_COST_CENTER} applied",
                   after={"tags_added": {c.TAG_COST_CENTER: c.DEFAULT_COST_CENTER}},
                   api_calls=[_call(name, resp)], saving=0.0)


def _stop_ec2(record, rc, now, run_id):
    if record.get("storage_class") == c.STORAGE_INSTANCE_STORE:
        # Hard-coded: an instance-store root is never stopped or terminated.
        return Outcome(c.DETECTED, "refused", note="instance-store root: never stopped (hard-coded)")
    inst = resource_id(record["resource_arn"])
    resp = client("ec2", record["region"]).stop_instances(InstanceIds=[inst])
    change = resp["StoppingInstances"][0]
    return Outcome(c.REMEDIATED, "stopped", note=f"StopInstances {inst}",
                   after={"state": change["CurrentState"]["Name"],
                          "previous_state": change["PreviousState"]["Name"]},
                   api_calls=[_call("ec2:StopInstances", resp)],
                   saving=prices.saving_stop(record.get("est_daily_cost_usd")),
                   set_attrs={"stopped_at": iso(now)})


def _stop_rds(record, rc, now, run_id):
    db = resource_id(record["resource_arn"])
    resp = client("rds", record["region"]).stop_db_instance(DBInstanceIdentifier=db)
    return Outcome(c.REMEDIATED, "stopped", note=f"StopDBInstance {db}",
                   after={"status": resp["DBInstance"]["DBInstanceStatus"]},
                   api_calls=[_call("rds:StopDBInstance", resp)],
                   saving=prices.saving_stop(record.get("est_daily_cost_usd")),
                   set_attrs={"stopped_at": iso(now)})


def _release(record, rc, now, run_id):
    if rc.facts.get("dns_referenced") or record.get("dns_referenced"):
        return Outcome(c.DETECTED, "refused", note="an A record points at this address: never released")
    ident = resource_id(record["resource_arn"])
    key = {"AllocationId": ident} if ident.startswith("eipalloc-") else {"PublicIp": ident}
    resp = client("ec2", record["region"]).release_address(**key)
    return Outcome(c.REMEDIATED, "released", note=f"ReleaseAddress {ident}",
                   after={"released": True, "public_ip": rc.facts.get("public_ip", record.get("public_ip"))},
                   api_calls=[_call("ec2:ReleaseAddress", resp)],
                   saving=prices.saving_eip_release(record["region"]))


def _snapshot_volume(record, rc, now, run_id):
    vol = resource_id(record["resource_arn"])
    tags = snapshot_tags(rc.tags)
    kwargs = {"VolumeId": vol,
              "Description": f"finops-framework: snapshot before deleting {vol} (run {run_id})"}
    if tags:
        kwargs["TagSpecifications"] = [{"ResourceType": "snapshot",
                                        "Tags": [{"Key": k, "Value": v} for k, v in tags.items()]}]
    resp = client("ec2", record["region"]).create_snapshot(**kwargs)
    sid = resp["SnapshotId"]
    return Outcome(c.SNAPSHOT_PENDING, "snapshot-started",
                   note=f"CreateSnapshot {sid} from {vol}; the volume is deleted on a later run once it completes",
                   after={"volume_state": rc.facts.get("state"), "snapshot_id": sid,
                          "snapshot_state": resp.get("State"), "snapshot_tags": tags},
                   api_calls=[_call("ec2:CreateSnapshot", resp)], snapshot_id=sid, saving=0.0,
                   set_attrs={"snapshot_id": sid, "snapshot_started_at": iso(now)})


def _delete_rds(record, rc, now, run_id):
    db = resource_id(record["resource_arn"])
    final = final_snapshot_id(db, now)
    resp = client("rds", record["region"]).delete_db_instance(
        DBInstanceIdentifier=db, SkipFinalSnapshot=False, FinalDBSnapshotIdentifier=final)
    return Outcome(c.REMEDIATED, "deleted-with-final-snapshot",
                   note=f"DeleteDBInstance {db}, final snapshot {final}",
                   after={"status": resp["DBInstance"]["DBInstanceStatus"], "final_snapshot_id": final},
                   api_calls=[_call("rds:DeleteDBInstance", resp)], snapshot_id=final,
                   saving=prices.saving_rds_delete(record["region"], record.get("instance_class"),
                                                   record.get("engine"), record.get("storage_type"),
                                                   record.get("allocated_storage_gib")),
                   set_attrs={"snapshot_id": final})


EXECUTORS = {
    (c.ACTION_TAG, c.WASTE_UNTAGGED): _tag,
    (c.ACTION_STOP, c.WASTE_EC2_IDLE): _stop_ec2,
    (c.ACTION_STOP, c.WASTE_RDS_IDLE): _stop_rds,
    (c.ACTION_RELEASE, c.WASTE_EIP_UNASSOCIATED): _release,
    (c.ACTION_SNAPSHOT_AND_DELETE, c.WASTE_EBS_UNATTACHED): _snapshot_volume,
    (c.ACTION_SNAPSHOT_AND_DELETE, c.WASTE_RDS_IDLE): _delete_rds,
}


def _from_error(action, err):
    code = error_code(err)
    if code in NOT_FOUND:
        return Outcome(c.RESOLVED, "resolved-resource-gone", note=f"resource went away before {action} ({code})")
    text = f"{code}: {err}" if code else f"{type(err).__name__}: {err}"
    return Outcome(c.FAILED, "action-failed", note=f"{action} failed", error=text[:500])


def execute(action, record, rc, now, run_id):
    """Run the planned action for one record. Never raises for an AWS error."""
    fn = EXECUTORS.get((action, record["waste_type"]))
    if fn is None:
        raise ValueError(f"no executor for {action} on {record['waste_type']}")
    try:
        return fn(record, rc, now, run_id)
    except (ClientError, BotoCoreError) as err:
        return _from_error(action, err)


# ------------------------------------------------- step 5: finish deletes ----

def snapshot_status(region, snapshot_id):
    """(state, progress, tags) of an EBS snapshot; state 'missing' if it is gone."""
    try:
        snaps = client("ec2", region).describe_snapshots(SnapshotIds=[snapshot_id]).get("Snapshots", [])
    except ClientError as err:
        if error_code(err) in NOT_FOUND:
            return "missing", None, {}
        raise
    if not snaps:
        return "missing", None, {}
    s = snaps[0]
    return s["State"], s.get("Progress"), {t["Key"]: t["Value"] for t in s.get("Tags", [])}


def delete_volume(record, snapshot_id, snapshot_tags_seen):
    """ec2:DeleteVolume once the snapshot shows completed. Never raises for an AWS error."""
    vol = resource_id(record["resource_arn"])
    try:
        resp = client("ec2", record["region"]).delete_volume(VolumeId=vol)
    except (ClientError, BotoCoreError) as err:
        out = _from_error("delete", err)
        out.snapshot_id = snapshot_id
        return out
    return Outcome(c.REMEDIATED, "volume-deleted",
                   note=f"DeleteVolume {vol} after snapshot {snapshot_id} completed",
                   after={"volume": "deleted", "snapshot_id": snapshot_id, "snapshot_state": "completed",
                          "snapshot_tags": snapshot_tags_seen},
                   api_calls=[_call("ec2:DeleteVolume", resp)], snapshot_id=snapshot_id,
                   saving=prices.saving_ebs_delete(record["region"], record.get("volume_type"),
                                                   record.get("size_gib")))
