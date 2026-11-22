"""finops_common.state: transition table, decide() and conditional writes."""
import datetime as dt

import boto3
import pytest

from finops_common import constants as c
from finops_common.state import (
    REMEDIATOR, SCANNER, SWEEP, TRANSITIONS, InvalidTransition, Observation,
    StateStore, check_transition, decide, iso, record_key,
)

ARN = "arn:aws:ec2:ap-southeast-1:123456789012:instance/i-0abc"
VOL = "arn:aws:ec2:ap-southeast-1:123456789012:volume/vol-0abc"
T0 = dt.datetime(2026, 11, 23, 1, 0, tzinfo=dt.timezone.utc)
T1 = T0 + dt.timedelta(hours=1)


def obs(result=c.MATCH, waste=c.WASTE_EC2_IDLE, arn=ARN, region="ap-southeast-1", **kw):
    rtype = c.RESOURCE_EBS_VOLUME if waste == c.WASTE_EBS_UNATTACHED else c.RESOURCE_EC2_INSTANCE
    return Observation(resource_arn=arn, waste_type=waste, resource_type=rtype,
                       region=region, result=result, **kw)


# ---------------------------------------------------------------- table ----

def test_transition_table_matches_design_document_section_7():
    """23 distinct (from, to) pairs: the 24 rows of Section 7, minus the 'held' row
    (no move), with IN_PROGRESS -> DETECTED shared by the remediator and the sweep."""
    assert len(TRANSITIONS) == 23
    assert TRANSITIONS[(c.IN_PROGRESS, c.DETECTED)] == {REMEDIATOR, SWEEP}
    assert TRANSITIONS[(c.PENDING_APPROVAL, c.DETECTED)] == {SWEEP}
    scanner_moves = {k for k, v in TRANSITIONS.items() if SCANNER in v}
    assert scanner_moves == {
        (None, c.DETECTED), (None, c.EXCLUDED), (c.DETECTED, c.EXCLUDED),
        (c.EXCLUDED, c.DETECTED), (c.DETECTED, c.RESOLVED), (c.RESOLVED, c.DETECTED),
        (c.REMEDIATED, c.DETECTED), (c.REMEDIATED, c.RESOLVED), (c.FAILED, c.DETECTED),
    }


@pytest.mark.parametrize("move", [
    (c.DETECTED, c.REMEDIATED, SCANNER),      # skipping IN_PROGRESS
    (c.DETECTED, c.IN_PROGRESS, SCANNER),     # only the remediator claims
    (c.RESOLVED, c.IN_PROGRESS, REMEDIATOR),
    (None, c.RESOLVED, SCANNER),
    (c.DETECTED, "DONE", SCANNER),            # not a status
])
def test_disallowed_moves_raise(move):
    with pytest.raises(InvalidTransition):
        check_transition(*move)


def test_same_status_refresh_is_allowed():
    check_transition(c.DETECTED, c.DETECTED, SCANNER)
    check_transition(c.SNAPSHOT_PENDING, c.SNAPSHOT_PENDING, REMEDIATOR)


# --------------------------------------------------------------- decide ----

def rec(status, **attrs):
    return {"status": status, **attrs}


@pytest.mark.parametrize("existing, observation, op, to", [
    (None, obs(), "create", c.DETECTED),
    (None, obs(excluded=True), "create", c.EXCLUDED),
    (None, obs(c.CLEAR), "none", None),
    (None, obs(c.UNKNOWN), "none", None),
    (rec(c.DETECTED), obs(), "update", c.DETECTED),
    (rec(c.DETECTED), obs(c.CLEAR), "update", c.RESOLVED),
    (rec(c.DETECTED), obs(c.UNKNOWN), "none", None),
    (rec(c.DETECTED), obs(excluded=True), "update", c.EXCLUDED),
    (rec(c.EXCLUDED), obs(), "update", c.DETECTED),
    (rec(c.EXCLUDED), obs(excluded=True), "none", None),
    (rec(c.EXCLUDED), obs(c.CLEAR), "none", None),
    (rec(c.RESOLVED), obs(), "update", c.DETECTED),
    (rec(c.RESOLVED), obs(c.CLEAR), "none", None),
    (rec(c.REMEDIATED), obs(active=False), "none", None),            # still stopped
    (rec(c.REMEDIATED), obs(c.CLEAR, active=False), "none", None),   # stopped != resolved
    (rec(c.REMEDIATED), obs(active=True), "update", c.DETECTED),     # restarted, idle
    (rec(c.REMEDIATED), obs(c.CLEAR, active=True), "update", c.RESOLVED),  # restarted, busy
    (rec(c.REMEDIATED), obs(waste=c.WASTE_EBS_UNATTACHED, arn=VOL), "none", None),
    (rec(c.FAILED, failure_count=1), obs(), "update", c.DETECTED),
    (rec(c.FAILED, failure_count=2), obs(), "none", None),           # held
    (rec(c.IN_PROGRESS), obs(c.CLEAR), "none", None),
    (rec(c.PENDING_APPROVAL), obs(c.CLEAR), "none", None),
    (rec(c.SNAPSHOT_PENDING), obs(), "none", None),
    (rec(c.REJECTED), obs(), "none", None),
])
def test_decide(existing, observation, op, to):
    d = decide(existing, observation)
    assert (d.op, d.to_status) == (op, to)
    if op != "none":
        check_transition(existing and existing["status"], to, SCANNER)


def test_decide_rds_restart_bumps_stop_cycles_ec2_does_not():
    rds = Observation(resource_arn="arn:aws:rds:ap-southeast-1:123456789012:db:s4",
                      waste_type=c.WASTE_RDS_IDLE, resource_type=c.RESOURCE_RDS_INSTANCE,
                      region="ap-southeast-1", result=c.MATCH, active=True)
    assert decide(rec(c.REMEDIATED), rds).bump_stop_cycles is True
    assert decide(rec(c.REMEDIATED), obs(active=True)).bump_stop_cycles is False


def test_observation_rejects_bad_values():
    with pytest.raises(ValueError):
        obs(result="MAYBE")
    with pytest.raises(ValueError):
        obs(waste="ec2-busy")


# ---------------------------------------------------------------- store ----

@pytest.fixture
def store(state_table, log):
    return StateStore(state_table.name, log, dynamodb=boto3.resource("dynamodb"))


def test_first_match_creates_detected(store):
    assert store.record(obs(est_daily_cost_usd=0.3168,
                            attributes={"storage_class": c.STORAGE_EBS}), now=T0) == "created:DETECTED"
    item = store.get(ARN, c.WASTE_EC2_IDLE)
    assert item["status"] == c.DETECTED
    assert item["first_seen"] == item["last_seen"] == "2026-11-23T01:00:00Z"
    assert item["consecutive_hits"] == 1
    assert item["stop_cycles"] == 0
    assert item["storage_class"] == "ebs"
    assert str(item["est_daily_cost_usd"]) == "0.3168"


def test_second_match_bumps_hits_and_last_seen(store):
    store.record(obs(), now=T0)
    assert store.record(obs(), now=T1) == "refreshed:DETECTED"
    item = store.get(ARN, c.WASTE_EC2_IDLE)
    assert item["consecutive_hits"] == 2
    assert item["first_seen"] == iso(T0) and item["last_seen"] == iso(T1)


def test_two_waste_types_on_one_resource_are_separate_records(store):
    """Deviation D7: S1 is both ec2-idle and untagged. Neither write is lost."""
    assert store.record(obs(), now=T0) == "created:DETECTED"
    assert store.record(obs(waste=c.WASTE_UNTAGGED), now=T0) == "created:DETECTED"
    assert store.get(ARN, c.WASTE_EC2_IDLE)["status"] == c.DETECTED
    assert store.get(ARN, c.WASTE_UNTAGGED)["status"] == c.DETECTED
    assert len(store.table.scan()["Items"]) == 2


def test_clear_resolves_and_resets_hits(store):
    store.record(obs(), now=T0)
    store.record(obs(), now=T1)
    assert store.record(obs(c.CLEAR), now=T1) == "DETECTED->RESOLVED"
    item = store.get(ARN, c.WASTE_EC2_IDLE)
    assert item["status"] == c.RESOLVED and item["consecutive_hits"] == 0


def test_unknown_changes_nothing(store):
    store.record(obs(), now=T0)
    before = store.get(ARN, c.WASTE_EC2_IDLE)
    assert store.record(obs(c.UNKNOWN, reason="no metric data"), now=T1) == "unchanged"
    assert store.get(ARN, c.WASTE_EC2_IDLE) == before


def test_resolved_then_match_restarts_first_seen_and_clears_alerted_at(store):
    store.record(obs(), now=T0)
    store.table.update_item(Key=record_key(ARN, c.WASTE_EC2_IDLE),
                            UpdateExpression="SET alerted_at = :a",
                            ExpressionAttributeValues={":a": iso(T0)})
    store.record(obs(c.CLEAR), now=T0)
    later = T0 + dt.timedelta(days=2)
    assert store.record(obs(), now=later) == "RESOLVED->DETECTED"
    item = store.get(ARN, c.WASTE_EC2_IDLE)
    assert item["first_seen"] == iso(later)
    assert "alerted_at" not in item
    assert item["consecutive_hits"] == 1


def test_lost_conditional_write_is_skipped_without_error(store, capsys):
    """Scanner reads DETECTED, the remediator claims the record, the scanner's write loses."""
    store.record(obs(), now=T0)
    stale = store.get(ARN, c.WASTE_EC2_IDLE)
    assert store.transition(ARN, c.WASTE_EC2_IDLE, c.DETECTED, c.IN_PROGRESS, actor=REMEDIATOR,
                            set_attrs={"claimed_at": iso(T1)})
    assert store.record(obs(c.CLEAR), existing=stale, now=T1) == "skipped"
    assert store.get(ARN, c.WASTE_EC2_IDLE)["status"] == c.IN_PROGRESS
    assert '"event": "conditional_write_skipped"' in capsys.readouterr().out


def test_create_race_second_writer_is_skipped(store):
    assert store.record(obs(), existing=None, now=T0) == "created:DETECTED"
    assert store.record(obs(), existing=None, now=T1) == "skipped"
    assert store.get(ARN, c.WASTE_EC2_IDLE)["last_seen"] == iso(T0)


def test_failed_record_retried_once_then_held(store):
    store.record(obs(), now=T0)
    store.transition(ARN, c.WASTE_EC2_IDLE, c.DETECTED, c.IN_PROGRESS, actor=REMEDIATOR)
    store.transition(ARN, c.WASTE_EC2_IDLE, c.IN_PROGRESS, c.FAILED, actor=REMEDIATOR,
                     increments={"failure_count": 1})
    assert store.record(obs(), now=T1) == "FAILED->DETECTED"
    store.transition(ARN, c.WASTE_EC2_IDLE, c.DETECTED, c.IN_PROGRESS, actor=REMEDIATOR)
    store.transition(ARN, c.WASTE_EC2_IDLE, c.IN_PROGRESS, c.FAILED, actor=REMEDIATOR,
                     increments={"failure_count": 1})
    assert store.get(ARN, c.WASTE_EC2_IDLE)["failure_count"] == 2
    assert store.record(obs(), now=T1) == "unchanged"
    assert store.get(ARN, c.WASTE_EC2_IDLE)["status"] == c.FAILED


def _remediate(store, arn, waste):
    store.transition(arn, waste, c.DETECTED, c.IN_PROGRESS, actor=REMEDIATOR)
    store.transition(arn, waste, c.IN_PROGRESS, c.REMEDIATED, actor=REMEDIATOR,
                     set_attrs={"action_taken": "stop"})


def test_rds_restart_still_idle_returns_to_detected_with_stop_cycle(store):
    db = "arn:aws:rds:ap-southeast-1:123456789012:db:finops-s4"
    rds = dict(resource_arn=db, waste_type=c.WASTE_RDS_IDLE,
               resource_type=c.RESOURCE_RDS_INSTANCE, region="ap-southeast-1")
    store.record(Observation(result=c.MATCH, **rds), now=T0)
    _remediate(store, db, c.WASTE_RDS_IDLE)
    assert store.mark_restarted(db, c.WASTE_RDS_IDLE, now=T1) is True
    assert store.mark_restarted(db, c.WASTE_RDS_IDLE, now=T1) is False  # set once only
    assert store.get(db, c.WASTE_RDS_IDLE)["restarted_at"] == iso(T1)
    assert store.record(Observation(result=c.MATCH, active=True, **rds), now=T1) == "REMEDIATED->DETECTED"
    item = store.get(db, c.WASTE_RDS_IDLE)
    assert item["stop_cycles"] == 1
    assert "restarted_at" not in item and "alerted_at" not in item


def test_stopped_by_framework_is_not_resolved_by_stopped_state(store):
    store.record(obs(), now=T0)
    _remediate(store, ARN, c.WASTE_EC2_IDLE)
    assert store.record(obs(c.CLEAR, active=False), now=T1) == "unchanged"
    assert store.get(ARN, c.WASTE_EC2_IDLE)["status"] == c.REMEDIATED


def test_query_status_uses_index_and_filters(store):
    store.record(obs(), now=T0)
    store.record(obs(waste=c.WASTE_UNTAGGED), now=T0)
    store.record(obs(waste=c.WASTE_EBS_UNATTACHED, arn=VOL, region="us-east-1"), now=T0)
    assert len(store.query_status(c.DETECTED)) == 3
    assert [i["waste_type"] for i in store.query_status(c.DETECTED, waste_type=c.WASTE_UNTAGGED)] == ["untagged"]
    assert len(store.query_status(c.DETECTED, region="us-east-1")) == 1
    assert store.query_status(c.RESOLVED) == []


def test_reconcile_missing_clears_only_unseen_records_in_clean_regions(store):
    vol_sg_gone = VOL
    vol_sg_seen = VOL + "-seen"
    vol_us = "arn:aws:ec2:us-east-1:123456789012:volume/vol-0us"
    for arn, region in ((vol_sg_gone, "ap-southeast-1"), (vol_sg_seen, "ap-southeast-1"),
                        (vol_us, "us-east-1")):
        store.record(obs(waste=c.WASTE_EBS_UNATTACHED, arn=arn, region=region), now=T0)

    # us-east-1 failed this run, so it is not in clean_regions.
    moved = store.reconcile_missing(c.WASTE_EBS_UNATTACHED, seen_arns={vol_sg_seen},
                                    clean_regions={"ap-southeast-1"}, now=T1)
    assert moved == 1
    assert store.get(vol_sg_gone, c.WASTE_EBS_UNATTACHED)["status"] == c.RESOLVED
    assert store.get(vol_sg_seen, c.WASTE_EBS_UNATTACHED)["status"] == c.DETECTED
    assert store.get(vol_us, c.WASTE_EBS_UNATTACHED)["status"] == c.DETECTED


def test_alert_guard_extra_condition_wins_once(store):
    """Phase 3 alert step: set alerted_at only if still empty (used here as a write test)."""
    store.record(obs(), now=T0)
    kw = dict(set_attrs={"alerted_at": iso(T1)}, extra_condition="attribute_not_exists(#al)",
              extra_names={"#al": "alerted_at"})
    assert store.transition(ARN, c.WASTE_EC2_IDLE, c.DETECTED, c.DETECTED, REMEDIATOR, **kw) is True
    assert store.transition(ARN, c.WASTE_EC2_IDLE, c.DETECTED, c.DETECTED, REMEDIATOR, **kw) is False
