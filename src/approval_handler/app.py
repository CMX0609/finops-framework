"""finops-approval-handler: the reply channel of the approval gate (Plan 6.0_Final, Phase 3).

Reached through its Lambda function URL (auth NONE). It never touches a
resource and never writes the state table.

GET   Shows a confirmation page with Approve and Reject buttons. Changes
      nothing, so an email security scanner or a preview that opens the link
      can't approve anything.
POST  The button. In order: the HMAC must match, the decision must be
      approve or reject, then ApprovalStore.consume() flips used from false to
      true only while expires_at is in the future. Only after that does the
      handler invoke finops-remediator asynchronously (InvocationType=Event)
      with the decision, and reply at once. A second click, a late click or a
      forged link changes nothing.
"""
import base64
import html
import json
import os
import time
from urllib.parse import parse_qs

import boto3

from finops_common import approvals as ap
from finops_common import tokens
from finops_common.approvals import ApprovalStore
from finops_common.log import get_logger
from finops_common.state import iso, utc_now

COMPONENT = "approval-handler"
DECISIONS = ("approve", "reject")

STYLE = """
body{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;max-width:40rem;margin:3rem auto;
padding:0 1rem;color:#1a1a1a;line-height:1.5}
h1{font-size:1.4rem}table{border-collapse:collapse;margin:1rem 0}
td{padding:.25rem .75rem .25rem 0;vertical-align:top}td:first-child{color:#666}
form{display:inline}button{font-size:1rem;padding:.6rem 1.4rem;margin:.5rem .5rem 0 0;border-radius:6px;
border:1px solid #888;cursor:pointer}.approve{background:#1f7a3a;color:#fff;border-color:#1f7a3a}
.reject{background:#fff;color:#a12020;border-color:#a12020}.note{color:#555;font-size:.9rem}
"""


class Deps:
    """Clients and settings, created once per container (tests replace them)."""

    def __init__(self, env=None, approvals=None, lam=None, key=None, log=None):
        env = os.environ if env is None else env
        self.log = log or get_logger(COMPONENT)
        self.approvals = approvals or ApprovalStore(env["APPROVALS_TABLE"], self.log)
        self.lam = lam or boto3.client("lambda")
        self.remediator = env.get("REMEDIATOR_FUNCTION", "finops-remediator")
        self._secret = env.get("SIGNING_KEY_SECRET_ARN")
        self._key = key

    def key(self):
        if self._key is None:
            self._key = tokens.load_key(self._secret)
        return self._key


_DEPS = None


def _deps():
    global _DEPS
    if _DEPS is None:
        _DEPS = Deps()
    return _DEPS


# ------------------------------------------------------------ responses ----

def page(status, title, body_html):
    doc = (f"<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\">"
           f"<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
           f"<meta name=\"referrer\" content=\"no-referrer\"><meta name=\"robots\" content=\"noindex\">"
           f"<title>{html.escape(title)}</title><style>{STYLE}</style></head>"
           f"<body><h1>{html.escape(title)}</h1>{body_html}</body></html>")
    return {"statusCode": status,
            "headers": {"Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store",
                        "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
                        "X-Content-Type-Options": "nosniff"},
            "body": doc}


def _p(text):
    return f"<p>{html.escape(text)}</p>"


INVALID = (403, "This approval link is not valid",
           "The link is incomplete or has been altered. Use the link exactly as it arrived in the email.")


def _status_page(req, now_epoch):
    """None when the request can still be decided, otherwise the page to show."""
    if req is None:
        return page(404, "Approval request not found",
                    _p("This request no longer exists. If the framework was redeployed, a new "
                       "request is sent once the finding is due again."))
    if req.get("used"):
        return page(409, "Already decided", _p("A decision was already recorded for this link. "
                                                "Each link works once."))
    if int(req["expires_at"]) <= now_epoch:
        return page(410, "This link has expired",
                    _p(f"It expired at {req.get('expires_at_iso', '?')} (UTC). Nothing was changed. "
                       "The framework sends a new request once the finding is due again."))
    return None


# --------------------------------------------------------------- routes ----

def on_get(params, deps, now):
    t, s = params.get("t", ""), params.get("s", "")
    if not tokens.verify(deps.key(), t, s):
        return page(*INVALID)
    req = deps.approvals.get(t)
    done = _status_page(req, int(now.timestamp()))
    if done:
        return done
    rid = req["resource_arn"].rsplit("/", 1)[-1] if "/" in req["resource_arn"] else req["resource_arn"].rsplit(":", 1)[-1]
    rows = "".join(f"<tr><td>{html.escape(k)}</td><td>{html.escape(str(v))}</td></tr>" for k, v in [
        ("Resource", rid), ("Waste type", req["waste_type"]), ("Action", req["action"]),
        ("Expires", f"{req.get('expires_at_iso', '?')} (UTC)"), ("ARN", req["resource_arn"])])
    hidden = (f"<input type=\"hidden\" name=\"t\" value=\"{html.escape(t)}\">"
              f"<input type=\"hidden\" name=\"s\" value=\"{html.escape(s)}\">")
    forms = (f"<form method=\"post\" action=\"/\">{hidden}"
             f"<button class=\"approve\" type=\"submit\" name=\"decision\" value=\"approve\">Approve</button></form>"
             f"<form method=\"post\" action=\"/\">{hidden}"
             f"<button class=\"reject\" type=\"submit\" name=\"decision\" value=\"reject\">Reject</button></form>")
    note = _p("Opening this page changed nothing. The framework checks the resource again "
              "before it acts, and does nothing if the waste has gone.")
    return page(200, "Approve this FinOps action?", f"<table>{rows}</table>{forms}"
                f"<div class=\"note\">{note}</div>")


def on_post(form, deps, now):
    t, s, decision = form.get("t", ""), form.get("s", ""), form.get("decision", "")
    if not tokens.verify(deps.key(), t, s):
        return page(*INVALID)
    if decision not in DECISIONS:
        return page(400, "Unknown decision", _p("Use the Approve or Reject button on the page."))
    outcome = deps.approvals.consume(t, now=now)
    if outcome != ap.CONSUMED:
        deps.log.info("decision_refused", token=t[:6], outcome=outcome, decision=decision)
        return _status_page(deps.approvals.get(t), int(now.timestamp())) or page(
            409, "Not recorded", _p("The request could not be recorded. Nothing was changed."))
    payload = {"source": "approval-handler", "token": t, "decision": decision, "decided_at": iso(now)}
    try:
        deps.lam.invoke(FunctionName=deps.remediator, InvocationType="Event",
                        Payload=json.dumps(payload).encode())
    except Exception:  # noqa: BLE001 - the token is spent; the sweep recovers the record
        deps.log.error("remediator_invoke_failed", exc_info=True, token=t[:6], decision=decision)
        return page(502, "Recorded, but not passed on",
                    _p("Your decision was recorded but could not be passed to the framework. Nothing "
                       "was changed. The request will expire and a new one is sent later."))
    deps.log.info("decision_accepted", token=t[:6], decision=decision)
    if decision == "approve":
        return page(200, "Approved", _p("The framework re-checks the resource now and acts only if the "
                                        "waste is still there. The result is recorded in the audit log."))
    return page(200, "Rejected", _p("Nothing will be done. The framework will not ask about this "
                                    "resource again until the hold period has passed."))


def _form(event):
    body = event.get("body") or ""
    if event.get("isBase64Encoded"):
        body = base64.b64decode(body).decode("utf-8", "replace")
    return {k: v[0] for k, v in parse_qs(body, keep_blank_values=True).items()}


def handler(event, context, deps=None, now=None):
    deps = deps or _deps()
    now = now or utc_now()
    started = time.monotonic()
    method = (event.get("requestContext", {}).get("http", {}).get("method") or "GET").upper()
    try:
        if method == "GET":
            resp = on_get(event.get("queryStringParameters") or {}, deps, now)
        elif method == "POST":
            resp = on_post(_form(event), deps, now)
        else:
            resp = page(405, "Method not allowed", _p("Open the link from the approval email."))
    except Exception:  # noqa: BLE001 - never show a stack trace to the browser
        deps.log.error("handler_failed", exc_info=True, method=method)
        resp = page(500, "Something went wrong", _p("Nothing was changed. Try the link again later."))
    deps.log.info("request_handled", method=method, status=resp["statusCode"],
                  ms=round((time.monotonic() - started) * 1000))
    return resp
