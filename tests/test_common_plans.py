"""finops_common.plans: the mode table (design document Section 8), alert and claim conditions."""
import datetime as dt

import pytest

from finops_common import constants as c
from finops_common.plans import claim_after, is_due, needs_alert, plan_action
from finops_common.settings import load_settings
from finops_common.state import iso

T0 = dt.datetime(2026, 11, 25, 2, 0, tzinfo=dt.timezone.utc)
ARN = "arn:aws:ec2:ap-southeast-1:123456789012:volume/vol-0abc"


def settings(mode="DRY_RUN", safety="LAB", auto="false", profile="TEST"):
    return load_settings({"AWS_REGION": "ap-southeast-1", "MODE": mode, "SAFETY_PROFILE": safety,
                          "ALLOW_AUTO_DESTRUCTIVE": auto, "PROFILE": profile})


def rec(waste, status=c.DETECTED, first_seen=T0, **attrs):
    return {"resource_arn": ARN, "waste_type": waste, "status": status,
            "first_seen": iso(first_seen), "last_seen": iso(first_seen), **attrs}


EC2 = rec(c.WASTE_EC2_IDLE, storage_class=c.STORAGE_EBS)
EC2_NVME = rec(c.WASTE_EC2_IDLE, storage_class=c.STORAGE_LOCAL_NVME)
EC2_ISTORE = rec(c.WASTE_EC2_IDLE, storage_class=c.STORAGE_INSTANCE_STORE)
EBS = rec(c.WASTE_EBS_UNATTACHED)
EIP = rec(c.WASTE_EIP_UNASSOCIATED, dns_referenced=False)
EIP_DNS = rec(c.WASTE_EIP_UNASSOCIATED, dns_referenced=True)
RDS = rec(c.WASTE_RDS_IDLE, stop_cycles=0)
RDS_ESC = rec(c.WASTE_RDS_IDLE, stop_cycles=3)
TAGS = rec(c.WASTE_UNTAGGED)

A, N, AP = c.GATE_AUTO, c.GATE_NONE, c.GATE_APPROVAL


# One row per cell of design document Section 8 (SafetyProfile=LAB, test-tagged unknown).
@pytest.mark.parametrize("record, dry, approval, active, active_auto", [
    (EC2,        ("stop", N), ("stop", AP), ("stop", A), ("stop", A)),
    (EC2_NVME,   ("stop", N), ("stop", AP), ("stop", AP), ("stop", AP)),
    (EC2_ISTORE, ("alert-only", N), ("alert-only", N), ("alert-only", N), ("alert-only", N)),
    (EBS,        ("snapshot-and-delete", N), ("snapshot-and-delete", AP),
                 ("snapshot-and-delete", AP), ("snapshot-and-delete", A)),
    (EIP,        ("release", N), ("release", AP), ("release", AP), ("release", A)),
    (EIP_DNS,    ("alert-only", N), ("alert-only", N), ("alert-only", N), ("alert-only", N)),
    (RDS,        ("stop", N), ("stop", AP), ("stop", A), ("stop", A)),
    (RDS_ESC,    ("snapshot-and-delete", N), ("snapshot-and-delete", AP),
                 ("snapshot-and-delete", AP), ("snapshot-and-delete", AP)),
    (TAGS,       ("tag", N), ("tag", A), ("tag", A), ("tag", A)),
])
def test_mode_table(record, dry, approval, active, active_auto):
    for s, expected in [(settings("DRY_RUN"), dry), (settings("APPROVAL"), approval),
                        (settings("ACTIVE"), active), (settings("ACTIVE", auto="true"), active_auto)]:
        plan = plan_action(record, s)
        assert (plan.action, plan.gate) == expected, (s.mode, s.allow_auto_destructive)


@pytest.mark.parametrize("mode", ["DRY_RUN", "APPROVAL", "ACTIVE"])
@pytest.mark.parametrize("record", [EBS, EIP, RDS_ESC])
def test_production_makes_every_delete_and_release_alert_only(mode, record):
    plan = plan_action(record, settings(mode, safety="PRODUCTION", auto="true"))
    assert (plan.action, plan.gate) == ("alert-only", N)
    assert plan.reason.startswith("PRODUCTION")


@pytest.mark.parametrize("record, expected", [(EC2, ("stop", A)), (RDS, ("stop", A)), (TAGS, ("tag", A))])
def test_production_still_stops_and_tags(record, expected):
    plan = plan_action(record, settings("ACTIVE", safety="PRODUCTION"))
    assert (plan.action, plan.gate) == expected


def test_lab_without_test_tag_is_alert_only_but_full_is_not():
    assert plan_action(EBS, settings("APPROVAL"), test_tagged=False).action == "alert-only"
    assert plan_action(EBS, settings("APPROVAL"), test_tagged=True).gate == AP
    assert plan_action(EBS, settings("APPROVAL", safety="FULL"), test_tagged=False).gate == AP
    # stop and tag are not destructive, so the test tag does not matter
    assert plan_action(EC2, settings("ACTIVE"), test_tagged=False).gate == A


def test_rds_escalation_threshold_comes_from_settings():
    s = load_settings({"AWS_REGION": "ap-southeast-1", "MODE": "APPROVAL",
                       "RDS_ESCALATE_AFTER_STOPS": "1"})
    assert plan_action(rec(c.WASTE_RDS_IDLE, stop_cycles=1), s).action == "snapshot-and-delete"
    assert plan_action(rec(c.WASTE_RDS_IDLE, stop_cycles=0), s).action == "stop"


def test_nvme_request_carries_data_loss_warning():
    assert "NVMe" in plan_action(EC2_NVME, settings("APPROVAL")).warning


def test_dry_run_reason_names_the_mode():
    assert plan_action(EC2, settings("DRY_RUN")).reason.startswith("DRY_RUN")


# ----------------------------------------------------------- conditions ----

def test_needs_alert_only_for_detected_without_alerted_at():
    assert needs_alert(EBS)
    assert not needs_alert({**EBS, "alerted_at": iso(T0)})
    assert not needs_alert({**EBS, "status": c.EXCLUDED})
    assert not needs_alert({**EBS, "status": c.PENDING_APPROVAL})


def test_dry_run_is_never_due():
    assert not is_due(TAGS, settings("DRY_RUN"), T0 + dt.timedelta(days=30))


def test_ebs_waits_out_grace_test_one_hour():
    s = settings("APPROVAL")
    assert claim_after(EBS, s) == T0 + dt.timedelta(hours=1)
    assert not is_due(EBS, s, T0 + dt.timedelta(minutes=59))
    assert is_due(EBS, s, T0 + dt.timedelta(hours=1))


def test_ebs_waits_14_days_under_standard():
    s = settings("APPROVAL", profile="STANDARD")
    assert not is_due(EBS, s, T0 + dt.timedelta(days=13, hours=23))
    assert is_due(EBS, s, T0 + dt.timedelta(days=14))


def test_ec2_and_tags_are_due_at_once():
    s = settings("ACTIVE")
    assert is_due(EC2, s, T0)
    assert is_due(TAGS, s, T0)


def test_rejection_holds_until_rejected_until():
    s = settings("APPROVAL")
    r = {**EBS, "rejected_until": iso(T0 + dt.timedelta(hours=3))}
    assert not is_due(r, s, T0 + dt.timedelta(hours=2))
    assert is_due(r, s, T0 + dt.timedelta(hours=3))


def test_alert_only_and_non_detected_are_never_due():
    s = settings("ACTIVE", auto="true")
    assert not is_due(EC2_ISTORE, s, T0 + dt.timedelta(days=1))
    assert not is_due(EIP_DNS, s, T0 + dt.timedelta(days=1))
    assert not is_due({**EC2, "status": c.IN_PROGRESS}, s, T0 + dt.timedelta(days=1))


def test_hold_until_blocks_claim_until_it_passes():
    s = settings("APPROVAL")
    r = {**EBS, "hold_until": iso(T0 + dt.timedelta(hours=3))}
    assert not is_due(r, s, T0 + dt.timedelta(hours=2))
    assert is_due(r, s, T0 + dt.timedelta(hours=3))
