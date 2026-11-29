"""finops-slack-notifier (Plan 6.0_Final, Phase 3, Step 3.8, W11, R11).

Subscribed to finops-alerts, so every message sent there by email also goes to
Slack: the remediator's finding digests and failure alerts, the anomaly
processor's anomaly alerts, and the CloudWatch error alarms. It is not
subscribed to finops-approvals, so approval links never reach Slack (design
document Section 13.12). As a second guard, any Lambda function URL text in a
message is replaced before posting.

For each SNS record:
  1. Format it for Slack: the Subject as a bold header and as the fallback
     text, the Message in a code block. A CloudWatch alarm message (JSON with
     AlarmName) is shown as name, new state, reason and time instead.
  2. POST it to the incoming webhook stored in finops/slack-webhook.

The webhook URL is a credential. It is read from Secrets Manager once and
cached for 5 minutes, and it is never logged or put in an error message:
errors carry the HTTP status or the error class only. A failed post raises,
so Lambda retries the event (2 retries) and finops-slack-notifier-errors fires.
"""
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
import uuid

import boto3

from finops_common.log import get_logger

COMPONENT = "slack-notifier"

SECRET_TTL_SECONDS = 300          # webhook URL cached for 5 minutes
POST_TIMEOUT_SECONDS = 5
BLOCK_TEXT_MAX = 2900             # Slack allows 3,000 characters per section text
MAX_BLOCKS = 45                   # Slack allows 50 blocks per message
CODE_FENCE = "```"
NO_SUBJECT = "finops-alerts message (no subject)"
LINK_REMOVED = "[approval link removed: approval links are sent by email only]"
CUT_NOTE = ("Message cut here for Slack ({0:,} more characters). "
            "The full text is in the finops-alerts email.")

WEBHOOK_PATTERN = re.compile(r"^https://hooks\.slack\.com/services/[A-Za-z0-9/_-]+$")
# A Lambda function URL: https://<url-id>.lambda-url.<region>.on.aws/...
# Approval links are built on the approval handler's function URL.
FUNCTION_URL = re.compile(
    r"https?://[^\s<>()\"']*\.lambda-url\.[a-z0-9-]+\.on\.aws[^\s<>()\"']*",
    re.IGNORECASE)
_ENTITY_START = re.compile(r"&[a-z]{0,3}$")


class SlackError(Exception):
    """A post to Slack failed. The message never contains the webhook URL."""


class Env:
    """Resource names from the function's environment (template.yaml)."""

    def __init__(self, env=None):
        env = os.environ if env is None else env
        self.slack_secret_arn = env["SLACK_SECRET_ARN"]


# ------------------------------------------------------------- formatting ----

def redact(text):
    """text with every Lambda function URL replaced, and how many were replaced."""
    return FUNCTION_URL.subn(LINK_REMOVED, text)


def escape(text):
    """Slack mrkdwn needs only &, < and > escaped."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def alarm_text(message):
    """A CloudWatch alarm notification as four readable lines, or None if the
    message is not one (not JSON, not an object, or no AlarmName)."""
    try:
        data = json.loads(message)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, dict) or not data.get("AlarmName"):
        return None

    def field(name):
        value = data.get(name)
        return "unknown" if value in (None, "") else str(value)

    return "\n".join([
        f"Alarm:   {field('AlarmName')}",
        f"State:   {field('NewStateValue')}",
        f"Reason:  {field('NewStateReason')}",
        f"Time:    {field('StateChangeTime')}",
    ])


def _split_line(line, limit):
    """An escaped line longer than limit, as pieces of at most limit characters,
    never cutting an &amp; / &lt; / &gt; entity in half."""
    pieces = []
    while len(line) > limit:
        cut = limit
        entity = _ENTITY_START.search(line[:cut])
        if entity:
            cut = entity.start()
        pieces.append(line[:cut])
        line = line[cut:]
    pieces.append(line)
    return pieces


def chunk(escaped, limit):
    """escaped text as pieces of at most limit characters, split at line ends
    where possible."""
    chunks, current = [], None
    for line in escaped.split("\n"):
        for piece in _split_line(line, limit):
            candidate = piece if current is None else current + "\n" + piece
            if len(candidate) <= limit:
                current = candidate
            else:
                chunks.append(current)
                current = piece
    chunks.append(current)
    return chunks


def build_payload(subject, message):
    """The Slack webhook payload for one SNS message, plus facts for the log."""
    subject = (subject or "").strip() or NO_SUBJECT
    message = "" if message is None else str(message)
    alarm = alarm_text(message)
    body = alarm if alarm is not None else message

    subject, removed_subject = redact(subject)
    body, removed_body = redact(body)
    # Three backticks inside the text would end the code block early.
    body = body.replace(CODE_FENCE, "` ` `").strip("\n") or "(empty message)"

    header = escape(subject)
    blocks = [{"type": "section", "text": {"type": "mrkdwn", "text": f"*{header}*"}}]
    inner = BLOCK_TEXT_MAX - 2 * len(CODE_FENCE) - 2     # room for ```\n ... \n```
    pieces = chunk(escape(body), inner)
    truncated = 0
    room = MAX_BLOCKS - 1                                 # the header takes one block
    if len(pieces) > room:
        kept = pieces[:room - 1]                          # the note takes one more
        truncated = sum(len(p) for p in pieces[room - 1:])
        pieces = kept
    for piece in pieces:
        blocks.append({"type": "section",
                       "text": {"type": "mrkdwn", "text": f"{CODE_FENCE}\n{piece}\n{CODE_FENCE}"}})
    if truncated:
        blocks.append({"type": "context",
                       "elements": [{"type": "mrkdwn", "text": CUT_NOTE.format(truncated)}]})
    payload = {"text": header, "blocks": blocks}
    facts = {"alarm": alarm is not None, "blocks": len(blocks),
             "links_removed": removed_subject + removed_body, "truncated_chars": truncated}
    return payload, facts


# ---------------------------------------------------------------- webhook ----

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A webhook never redirects; following one could post the alert elsewhere."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def post_webhook(url, payload, opener=None, timeout=POST_TIMEOUT_SECONDS):
    """POST payload to the webhook. Success is HTTP 200 with body "ok";
    anything else raises SlackError naming the status or error class only."""
    if not isinstance(url, str) or not WEBHOOK_PATTERN.match(url):
        raise SlackError("the stored secret is not a Slack incoming-webhook URL")
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=data, method="POST",
                                     headers={"Content-Type": "application/json; charset=utf-8"})
    try:
        with (opener or _OPENER).open(request, timeout=timeout) as response:
            status = response.status
            body = response.read(64).decode("utf-8", "replace").strip()
    except urllib.error.HTTPError as exc:
        raise SlackError(f"Slack answered HTTP {exc.code}") from None
    except (TimeoutError, urllib.error.URLError, OSError) as exc:
        raise SlackError(f"post to Slack failed: {type(exc).__name__}") from None
    if status != 200 or body != "ok":
        raise SlackError(f"Slack answered HTTP {status} without ok")
    return status


class WebhookCache:
    """SecretString of finops/slack-webhook, read at most once per TTL."""

    def __init__(self, secret_id, client=None, ttl=SECRET_TTL_SECONDS, clock=time.monotonic):
        self.secret_id = secret_id
        self._client = client
        self.ttl = ttl
        self.clock = clock
        self._value = None
        self._read_at = None
        self._lock = threading.Lock()

    def get(self):
        with self._lock:
            now = self.clock()
            if self._value is None or now - self._read_at >= self.ttl:
                client = self._client or boto3.client("secretsmanager")
                self._value = client.get_secret_value(SecretId=self.secret_id)["SecretString"].strip()
                self._read_at = now
            return self._value


# --------------------------------------------------------------- notifier ----

class Notifier:
    def __init__(self, webhook, log, opener=None):
        self.webhook = webhook
        self.log = log
        self.opener = opener

    def handle(self, event):
        records = event.get("Records") if isinstance(event, dict) else None
        sns_records = [r["Sns"] for r in records or []
                       if isinstance(r, dict) and isinstance(r.get("Sns"), dict)]
        if not sns_records:
            self.log.warning("event_not_sns",
                             event_keys=sorted(event) if isinstance(event, dict) else None)
            return {"component": COMPONENT, "posted": 0, "ignored": 1}
        for sns in sns_records:
            self.post(sns)
        summary = {"component": COMPONENT, "posted": len(sns_records), "ignored": 0}
        self.log.info("invocation_complete", **summary)
        return summary

    def post(self, sns):
        payload, facts = build_payload(sns.get("Subject"), sns.get("Message"))
        message_id = sns.get("MessageId")
        try:
            post_webhook(self.webhook.get(), payload, opener=self.opener)
        except SlackError as exc:
            self.log.error("slack_post_failed", sns_message_id=message_id, error=str(exc))
            raise
        self.log.info("slack_posted", sns_message_id=message_id, **facts)


_CACHE = {}


def _webhook(secret_id):
    """One cache per container, so warm invocations reuse the URL for 5 minutes."""
    if secret_id not in _CACHE:
        _CACHE[secret_id] = WebhookCache(secret_id)
    return _CACHE[secret_id]


def handler(event, context):
    request_id = (getattr(context, "aws_request_id", None) or uuid.uuid4().hex)[:12]
    log = get_logger(COMPONENT).bind(request_id=request_id)
    return Notifier(_webhook(Env().slack_secret_arn), log).handle(event)
