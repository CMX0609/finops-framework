"""finops_common.state, Phase 3: alert, claim and sweep writes (moto, no live AWS)."""
import datetime as dt

import pytest

from finops_common import constants as c
from finops_common.state import StateStore, iso, record_key

VOL = "arn:aws:ec2:ap-southeast-1:123456789012:volume/vol-0abc"
T0 = dt.datetime(2026, 11, 25, 2, 0, tzinfo=dt.timezone.utc)
MIN = dt.timedelta(minutes=1)


@pytest.fixture
def store(state_table, log):
    return StateStore(state_table.name, log)


def put(table, status, waste=c.WASTE_EBS_UNATTACHED, arn=VOL, **attrs):
    item = {**record_key(arn, waste), "status": status, "region": "ap-southeast-1",
            "resource_type": c.RESOURCE_EBS_VOLUME, "first_seen": iso(T0), "last_seen": iso(T0),
            "consecutive_hits": 1, "failure_count": 0, **attrs}
    table.put_item(Item=item)
    return item


def get(store, waste=c.WASTE_EBS_UNATTACHED, arn=VOL):
    return store.get(arn, waste)


# ---------------------------------------------------------------- alert ----

def test_mark_alerted_wins_once(store, state_table):
    item = put(state_table, c.DETECTED)
    assert store.mark_alerted(item, now=T0) is True
    # a second run that read the record before the first write loses the condition
    assert store.mark_alerted(item, now=T0 + MIN) is False
    assert get(store)["alerted_at"] == iso(T0)


def test_mark_alerted_skips_record_no_longer_detected(store, state_table):
    item = put(state_table, c.DETECTED)
    state_table.update_item(Key=record_key(VOL, item["waste_type"]),
                            UpdateExpression="SET #s = :r",
                            ExpressionAttributeNames={"#s": "status"},
                            ExpressionAttributeValues={":r": c.RESOLVED})
    assert store.mark_alerted(item, now=T0) is False
    assert "alerted_at" not in get(store)


# ---------------------------------------------------------------- claim ----

def test_claim_moves_to_in_progress_with_claimed_at(store, state_table):
    item = put(state_table, c.DETECTED)
    assert store.claim(item, now=T0) is True
    rec = get(store)
    assert (rec["status"], rec["claimed_at"]) == (c.IN_PROGRESS, iso(T0))


def test_concurrent_claim_only_one_wins(store, state_table):
    item = put(state_table, c.DETECTED)
    assert store.claim(item, now=T0) is True
    assert store.claim(item, now=T0) is False


def test_claim_refused_while_rejected_until_in_future(store, state_table):
    item = put(state_table, c.DETECTED, rejected_until=iso(T0 + dt.timedelta(hours=1)))
    assert store.claim(item, now=T0) is False
    assert store.claim(item, now=T0 + dt.timedelta(hours=1)) is True


# ---------------------------------------------------------------- sweep ----

def test_sweep_resets_lease_older_than_15_minutes(store, state_table):
    put(state_table, c.IN_PROGRESS, claimed_at=iso(T0))
    assert store.sweep(now=T0 + 14 * MIN)["lease_expired"] == 0
    assert get(store)["status"] == c.IN_PROGRESS
    assert store.sweep(now=T0 + 15 * MIN)["lease_expired"] == 1
    rec = get(store)
    assert rec["status"] == c.DETECTED and "claimed_at" not in rec


def test_sweep_leaves_refreshed_lease_alone(store, state_table):
    """The sweep read an old claimed_at, but the remediator renewed it first."""
    put(state_table, c.IN_PROGRESS, claimed_at=iso(T0))
    ok = store._sweep_write({"resource_arn": VOL, "waste_type": c.WASTE_EBS_UNATTACHED},
                            c.IN_PROGRESS, ["claimed_at"], "claimed_at", iso(T0 - MIN))
    assert ok is False
    assert get(store)["status"] == c.IN_PROGRESS


def test_sweep_ends_rejection_only_after_rejected_until(store, state_table):
    put(state_table, c.REJECTED, rejected_until=iso(T0 + dt.timedelta(hours=1)))
    assert store.sweep(now=T0)["rejection_ended"] == 0
    assert store.sweep(now=T0 + dt.timedelta(hours=1))["rejection_ended"] == 1
    assert get(store)["status"] == c.DETECTED


def test_sweep_keeps_alerted_at_on_rejection_end(store, state_table):
    put(state_table, c.REJECTED, rejected_until=iso(T0), alerted_at=iso(T0))
    store.sweep(now=T0 + MIN)
    assert get(store)["alerted_at"] == iso(T0)


def test_sweep_resets_expired_approval_and_clears_token(store, state_table):
    put(state_table, c.PENDING_APPROVAL, approval_token="tok1",
        approval_expires_at=iso(T0 + dt.timedelta(hours=1)))
    assert store.sweep(now=T0 + 59 * MIN, token_exists=lambda t: True)["approval_expired"] == 0
    counts = store.sweep(now=T0 + dt.timedelta(hours=1), token_exists=lambda t: True)
    assert counts["approval_expired"] == 1
    rec = get(store)
    assert rec["status"] == c.DETECTED
    assert "approval_token" not in rec and "approval_expires_at" not in rec


def test_sweep_resets_pending_whose_token_is_gone(store, state_table):
    """M3: deleting a token from finops-approvals by hand returns the record to DETECTED."""
    put(state_table, c.PENDING_APPROVAL, approval_token="tok1",
        approval_expires_at=iso(T0 + dt.timedelta(hours=72)))
    counts = store.sweep(now=T0, token_exists=lambda t: False)
    assert counts["token_missing"] == 1
    assert get(store)["status"] == c.DETECTED


def test_sweep_keeps_pending_with_live_token(store, state_table):
    put(state_table, c.PENDING_APPROVAL, approval_token="tok1",
        approval_expires_at=iso(T0 + dt.timedelta(hours=72)))
    assert store.sweep(now=T0, token_exists=lambda t: t == "tok1")["token_missing"] == 0
    assert get(store)["status"] == c.PENDING_APPROVAL


def test_sweep_never_resets_on_token_lookup_error(store, state_table):
    put(state_table, c.PENDING_APPROVAL, approval_token="tok1",
        approval_expires_at=iso(T0 + dt.timedelta(hours=72)))

    def boom(_token):
        raise RuntimeError("throttled")

    counts = store.sweep(now=T0, token_exists=boom)
    assert (counts["token_missing"], counts["skipped"]) == (0, 1)
    assert get(store)["status"] == c.PENDING_APPROVAL


def test_sweep_without_token_check_only_uses_expiry(store, state_table):
    put(state_table, c.PENDING_APPROVAL, approval_token="tok1",
        approval_expires_at=iso(T0 + dt.timedelta(hours=72)))
    assert store.sweep(now=T0)["token_missing"] == 0
    assert get(store)["status"] == c.PENDING_APPROVAL


def test_sweep_ignores_other_statuses(store, state_table):
    put(state_table, c.SNAPSHOT_PENDING, claimed_at=iso(T0 - dt.timedelta(hours=5)))
    put(state_table, c.DETECTED, waste=c.WASTE_UNTAGGED)
    counts = store.sweep(now=T0, token_exists=lambda t: False)
    assert sum(counts.values()) == 0
    assert get(store)["status"] == c.SNAPSHOT_PENDING
