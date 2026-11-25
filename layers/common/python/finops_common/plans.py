"""Remediation planning: design document Section 8 (mode table) as pure functions.

plan_action() says what the framework would do with one finding and how that
action may run under the current Mode, SafetyProfile and AllowAutoDestructive:

    gate "none"      alert only. Nothing is claimed (every DRY_RUN finding,
                     instance-store roots, DNS-referenced addresses, destructive
                     actions under PRODUCTION).
    gate "approval"  claim, live re-check, then send an approval request.
    gate "auto"      claim, live re-check, then act.

In DRY_RUN, action still names what would follow, so the digest and the audit
record can show it (the dry-run test in IR Section 3.1.3).

needs_alert() and is_due() are the alert and claim conditions of the scheduled
remediator run (Plan 6.0_Final, Phase 3, steps 2 and 3). No AWS calls here.
"""
from dataclasses import dataclass

from . import constants as c
from .state import parse_iso


@dataclass(frozen=True)
class Plan:
    action: str          # c.ACTION_*: what the framework would do
    gate: str            # c.GATE_*: how it may run under the current mode
    reason: str
    warning: str = ""    # shown in the approval request (for example local NVMe data loss)

    @property
    def acts(self):
        return self.gate != c.GATE_NONE


def _natural_action(record, settings):
    """(action, reason, warning, approval_always) before mode and safety apply."""
    waste = record["waste_type"]

    if waste == c.WASTE_EC2_IDLE:
        storage = record.get("storage_class", c.STORAGE_EBS)
        if storage == c.STORAGE_INSTANCE_STORE:
            return (c.ACTION_ALERT_ONLY, "instance-store root: never stopped or terminated (hard-coded)",
                    "", False)
        if storage == c.STORAGE_LOCAL_NVME:
            return (c.ACTION_STOP, "idle EC2 with local NVMe: stop needs approval in every mode",
                    "Stopping this instance erases its local NVMe instance-store data.", True)
        return c.ACTION_STOP, "idle EC2, EBS-backed", "", False

    if waste == c.WASTE_EBS_UNATTACHED:
        return c.ACTION_SNAPSHOT_AND_DELETE, "unattached EBS volume: snapshot, then delete", "", False

    if waste == c.WASTE_EIP_UNASSOCIATED:
        if record.get("dns_referenced"):
            return (c.ACTION_ALERT_ONLY, "a Route 53 A record points at this address: never released",
                    "", False)
        return c.ACTION_RELEASE, "unassociated Elastic IP", "", False

    if waste == c.WASTE_RDS_IDLE:
        cycles = int(record.get("stop_cycles", 0))
        if cycles >= settings.rds_escalate_after_stops:
            return (c.ACTION_SNAPSHOT_AND_DELETE,
                    f"idle again after {cycles} stop cycle(s): final snapshot, then delete",
                    "The DB instance is deleted after a final snapshot.", True)
        return c.ACTION_STOP, "idle RDS instance", "", False

    if waste == c.WASTE_UNTAGGED:
        return c.ACTION_TAG, f"missing {c.TAG_COST_CENTER}: tag {c.TAG_COST_CENTER}={c.DEFAULT_COST_CENTER}", "", False

    raise ValueError(f"unknown waste_type {waste!r}")


def plan_action(record, settings, test_tagged=None):
    """The planned action and its gate for one finding.

    test_tagged: True/False once the live re-check has read the resource's
    tags, None when not known yet (for example in the alert digest). Under
    LAB a destructive action on a resource without finops-test=true becomes
    alert-only, because the role would refuse it.
    """
    action, reason, warning, approval_always = _natural_action(record, settings)

    if action == c.ACTION_ALERT_ONLY:
        return Plan(action, c.GATE_NONE, reason)

    if action in c.DESTRUCTIVE_ACTIONS:
        if settings.safety_profile == c.SAFETY_PRODUCTION:
            return Plan(c.ACTION_ALERT_ONLY, c.GATE_NONE,
                        f"PRODUCTION: the role has no delete or release permission (would: {action})")
        if settings.safety_profile == c.SAFETY_LAB and test_tagged is False:
            return Plan(c.ACTION_ALERT_ONLY, c.GATE_NONE,
                        f"LAB: delete and release only on {c.TAG_TEST}=true resources (would: {action})")

    if settings.mode == c.MODE_DRY_RUN:
        return Plan(action, c.GATE_NONE, f"DRY_RUN: alert only. {reason}", warning)

    if action == c.ACTION_TAG:
        return Plan(action, c.GATE_AUTO, reason)        # tag immediately in APPROVAL and ACTIVE

    if settings.mode == c.MODE_APPROVAL or approval_always:
        return Plan(action, c.GATE_APPROVAL, reason, warning)

    # ACTIVE
    if action in c.DESTRUCTIVE_ACTIONS and not settings.allow_auto_destructive:
        return Plan(action, c.GATE_APPROVAL, f"{reason} (AllowAutoDestructive=false)", warning)
    return Plan(action, c.GATE_AUTO, reason, warning)


def needs_alert(record):
    """Step 2: a DETECTED finding not yet alerted in this appearance."""
    return record.get("status") == c.DETECTED and not record.get("alerted_at")


def claim_after(record, settings):
    """Earliest time the finding may be claimed (first_seen + grace)."""
    return parse_iso(record["first_seen"]) + settings.claim_delay(record["waste_type"])


def is_due(record, settings, now, plan=None):
    """Step 3: DETECTED, the planned action can run, grace passed, no active rejection.

    hold_until is set when a live re-check turned the action into alert-only
    (for example LAB and no finops-test=true tag), so the record is not claimed
    again every run; it is looked at again once the hold has passed.
    """
    if record.get("status") != c.DETECTED:
        return False
    plan = plan or plan_action(record, settings)
    if not plan.acts:
        return False
    if now < claim_after(record, settings):
        return False
    rejected_until = record.get("rejected_until")
    if rejected_until and now < parse_iso(rejected_until):
        return False
    hold_until = record.get("hold_until")
    if hold_until and now < parse_iso(hold_until):
        return False
    return True
