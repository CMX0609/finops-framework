"""finops-approval-handler (Step 3.5b, pytest + moto). GET changes nothing; POST verifies, consumes once."""
import base64
import datetime as dt
import json
from urllib.parse import urlencode

import pytest

from finops_common import tokens
from finops_common.approvals import ApprovalStore
from approval_handler import app

T0 = dt.datetime(2026, 11, 25, 3, 15, tzinfo=dt.timezone.utc)
KEY = "k" * 64
VOL = "arn:aws:ec2:ap-southeast-1:123456789012:volume/vol-0aaa"


class FakeLambda:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def invoke(self, **kw):
        if self.fail:
            raise RuntimeError("throttled")
        self.calls.append(kw)
        return {"StatusCode": 202}


@pytest.fixture
def deps(approvals_table, log):
    store = ApprovalStore(approvals_table.name, log)
    store.create("tok1", VOL, "ebs-unattached", "snapshot-and-delete", T0 + dt.timedelta(hours=1), now=T0)
    return app.Deps(env={"APPROVALS_TABLE": approvals_table.name}, approvals=store, lam=FakeLambda(),
                    key=KEY, log=log)


def get(deps, t="tok1", s=None, now=T0 + dt.timedelta(minutes=1)):
    s = tokens.sign(KEY, t) if s is None else s
    return app.handler({"requestContext": {"http": {"method": "GET"}},
                        "queryStringParameters": {"t": t, "s": s}}, None, deps=deps, now=now)


def post(deps, decision="approve", t="tok1", s=None, now=T0 + dt.timedelta(minutes=2), b64=False):
    s = tokens.sign(KEY, t) if s is None else s
    body = urlencode({"t": t, "s": s, "decision": decision})
    if b64:
        body = base64.b64encode(body.encode()).decode()
    return app.handler({"requestContext": {"http": {"method": "POST"}}, "body": body,
                        "isBase64Encoded": b64}, None, deps=deps, now=now)


def used(deps):
    return deps.approvals.get("tok1")["used"]


def test_get_shows_confirmation_and_changes_nothing(deps):
    """M3: opening an approval link with a plain GET changes nothing."""
    resp = get(deps)
    assert resp["statusCode"] == 200
    assert 'value="approve"' in resp["body"] and 'value="reject"' in resp["body"]
    assert "vol-0aaa" in resp["body"] and resp["headers"]["Cache-Control"] == "no-store"
    assert used(deps) is False and deps.lam.calls == []


@pytest.mark.parametrize("t, s", [("tok1", "forged"), ("tok1", ""), ("", "")])
def test_get_with_bad_signature_is_403(deps, t, s):
    assert get(deps, t=t, s=s)["statusCode"] == 403


def test_get_unknown_token_is_404(deps):
    assert get(deps, t="never-issued")["statusCode"] == 404


def test_get_expired_is_410(deps):
    assert get(deps, now=T0 + dt.timedelta(hours=1))["statusCode"] == 410


def test_post_approve_consumes_and_invokes_remediator_async(deps):
    resp = post(deps)
    assert resp["statusCode"] == 200 and "Approved" in resp["body"]
    assert used(deps) is True
    [call] = deps.lam.calls
    assert call["FunctionName"] == "finops-remediator" and call["InvocationType"] == "Event"
    payload = json.loads(call["Payload"])
    assert payload == {"source": "approval-handler", "token": "tok1", "decision": "approve",
                       "decided_at": "2026-11-25T03:17:00Z"}


def test_second_click_is_refused_and_acts_once(deps):
    """M3: clicking Approve twice on the same link acts once; the second click is refused."""
    assert post(deps)["statusCode"] == 200
    second = post(deps, now=T0 + dt.timedelta(minutes=3))
    assert second["statusCode"] == 409 and "Already decided" in second["body"]
    assert len(deps.lam.calls) == 1


def test_reject_after_approve_is_refused_too(deps):
    post(deps)
    assert post(deps, decision="reject")["statusCode"] == 409
    assert len(deps.lam.calls) == 1


def test_late_click_is_refused(deps):
    resp = post(deps, now=T0 + dt.timedelta(hours=1))
    assert resp["statusCode"] == 410 and used(deps) is False and deps.lam.calls == []


def test_forged_post_changes_nothing(deps):
    assert post(deps, s="forged")["statusCode"] == 403
    assert used(deps) is False and deps.lam.calls == []


def test_unknown_decision_is_400_and_not_consumed(deps):
    assert post(deps, decision="delete")["statusCode"] == 400
    assert used(deps) is False


def test_base64_body_is_accepted(deps):
    assert post(deps, decision="reject", b64=True)["statusCode"] == 200
    assert json.loads(deps.lam.calls[0]["Payload"])["decision"] == "reject"


def test_invoke_failure_is_502_and_token_spent(deps):
    deps.lam = FakeLambda(fail=True)
    assert post(deps)["statusCode"] == 502
    assert used(deps) is True


def test_other_methods_are_405(deps):
    resp = app.handler({"requestContext": {"http": {"method": "PUT"}}}, None, deps=deps, now=T0)
    assert resp["statusCode"] == 405


def test_page_escapes_html(deps):
    deps.approvals.create("tok2", "arn:aws:ec2:x:1:volume/<script>", "ebs-unattached", "x",
                          T0 + dt.timedelta(hours=1), now=T0)
    body = get(deps, t="tok2")["body"]
    assert "<script>" not in body and "&lt;script&gt;" in body
