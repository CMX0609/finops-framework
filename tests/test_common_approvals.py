"""finops_common.approvals: create, get, exists and the one-time consume (moto)."""
import datetime as dt

import pytest
from botocore.exceptions import ClientError

from finops_common import approvals as ap
from finops_common.approvals import ApprovalStore

T0 = dt.datetime(2026, 11, 25, 3, 15, tzinfo=dt.timezone.utc)
VOL = "arn:aws:ec2:ap-southeast-1:123456789012:volume/vol-0aaa"


@pytest.fixture
def store(approvals_table, log):
    return ApprovalStore(approvals_table.name, log)


def make(store, token="tok1", ttl=dt.timedelta(hours=1)):
    store.create(token, VOL, "ebs-unattached", "snapshot-and-delete", T0 + ttl, now=T0)


def test_create_and_get(store):
    make(store)
    item = store.get("tok1")
    assert item["resource_arn"] == VOL and item["waste_type"] == "ebs-unattached"
    assert item["action"] == "snapshot-and-delete" and item["used"] is False
    assert int(item["expires_at"]) == int((T0 + dt.timedelta(hours=1)).timestamp())
    assert item["expires_at_iso"] == "2026-11-25T04:15:00Z"
    assert store.exists("tok1") and not store.exists("nope") and store.get("") is None


def test_create_never_overwrites(store):
    make(store)
    with pytest.raises(ClientError):
        make(store)


def test_consume_once_then_already_used(store):
    """M3: clicking Approve twice acts once; the second click is refused."""
    make(store)
    assert store.consume("tok1", now=T0 + dt.timedelta(minutes=5)) == ap.CONSUMED
    assert store.consume("tok1", now=T0 + dt.timedelta(minutes=6)) == ap.ALREADY_USED
    assert store.get("tok1")["used"] is True


def test_consume_after_expiry_is_refused(store):
    make(store)
    assert store.consume("tok1", now=T0 + dt.timedelta(hours=1)) == ap.EXPIRED
    assert store.get("tok1")["used"] is False


def test_consume_unknown_token(store):
    assert store.consume("never-issued", now=T0) == ap.MISSING
