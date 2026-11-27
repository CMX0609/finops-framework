"""finops-anomaly-processor (Plan 6.0_Final, Phase 3, Step 3.7).

Subscribed to finops-anomaly-raw, where AWS Cost Anomaly Detection publishes
each individual alert (finops-anomaly-sub, IMMEDIATE, $1 threshold). This is
where the two detection tracks meet: the scanners' findings and AWS's
ML-based spend anomalies both reach finops-alerts (email now, Slack from
Step 3.8, because the Slack notifier subscribes to finops-alerts).

For each SNS record:
  1. Normalise the AWS message into service, region, root cause and dollar
     impact (design document Section 13.11 has the field mapping).
  2. Write one JSON record to
     anomalies/year=/month=/day=/anomaly-<time>-<anomalyId>-<MessageId>.json
     in the reports bucket. Date and time come from the SNS Timestamp, so a
     Lambda retry overwrites the same key instead of adding a second record.
  3. Publish a readable alert to finops-alerts.

The S3 write comes before the email, so an email never points at a missing
file. A failed write or publish raises, so Lambda retries the event (2 retries)
and finops-anomaly-processor-errors fires. A message that can't be read (not
JSON, not an object, no anomalyId) is stored as an anomaly-unparsed record and
reported in its own email, without raising: a retry can't fix it.

Every notification is stored and emailed. AWS sends further alerts for the
same anomaly while it continues, each with a new SNS MessageId, so each one is
a separate record and Phase 4 counts anomalies by anomaly_id.

The framework takes no action on an anomaly, and an anomaly's dollar impact
is never counted as a saving (R13).
"""
import datetime as dt
import json
import math
import os
import re
import uuid

import boto3

from finops_common.log import get_logger
from finops_common.state import iso, utc_now

COMPONENT = "anomaly-processor"
SCHEMA_VERSION = 1
# SNS Publish: "Subjects must be UTF-8 text with no line breaks or control
# characters, and less than 100 characters long." AWS doesn't say whether that
# counts characters or bytes, so subjects are kept to 99 UTF-8 bytes, which
# satisfies both readings even with the 3-byte ellipsis.
SUBJECT_MAX_BYTES = 99
ELLIPSIS = "…"        # the single character "…"
REGION_MAX_BYTES = 30      # a longer region text is shortened too, so the service keeps some room
RAW_PREVIEW = 1000         # characters of an unreadable message quoted in its email
KEY_PART_MAX = 128         # longest anomalyId / MessageId used in an S3 key
_KEY_SAFE = re.compile(r"[^A-Za-z0-9._-]")


class Unparsed(Exception):
    """The message is not a Cost Anomaly Detection alert this code can read."""


class Env:
    """Resource names from the function's environment (template.yaml)."""

    def __init__(self, env=None):
        env = os.environ if env is None else env
        self.alerts_topic_arn = env["ALERTS_TOPIC_ARN"]
        self.reports_bucket = env["REPORTS_BUCKET"]


# ---------------------------------------------------------------- helpers ----

def date_prefix(prefix, ts):
    return f"{prefix}/year={ts:%Y}/month={ts:%m}/day={ts:%d}/"


def key_part(text):
    """Characters safe in an S3 key and a Hive-style partition path."""
    return _KEY_SAFE.sub("_", str(text))[:KEY_PART_MAX]


def parse_sns_time(text):
    """SNS Timestamp (2026-11-28T03:04:05.123Z) as a UTC datetime, seconds precision."""
    try:
        ts = dt.datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=dt.timezone.utc)
    return ts.astimezone(dt.timezone.utc).replace(microsecond=0)


def _text(value):
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _number(value, name, warnings, required=True):
    """A float from a number or a numeric string. Anything else is None plus a warning."""
    if value is None:
        if required:
            warnings.append(f"missing: {name}")
        return None
    if isinstance(value, bool):
        warnings.append(f"not a number: {name}")
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        warnings.append(f"not a number: {name}")
        return None
    if not math.isfinite(number):
        warnings.append(f"not a number: {name}")
        return None
    return round(number, 4)


def _dict(value):
    return value if isinstance(value, dict) else {}


def money(value):
    return "unknown" if value is None else f"USD {value:,.2f}"


# -------------------------------------------------------------- normalise ----

def _root_causes(data, warnings):
    raw = data.get("rootCauses")
    if raw is None:
        warnings.append("missing: rootCauses")
        return []
    if not isinstance(raw, list):
        warnings.append("not a list: rootCauses")
        return []
    causes = []
    for i, entry in enumerate(raw):
        if not isinstance(entry, dict):
            warnings.append(f"not an object: rootCauses[{i}]")
            continue
        causes.append({
            "service": _text(entry.get("service")),
            "region": _text(entry.get("region")),
            "usage_type": _text(entry.get("usageType")),
            "linked_account": _text(entry.get("linkedAccount")),
            "linked_account_name": _text(entry.get("linkedAccountName")),
            "contribution_usd": _number(_dict(entry.get("impact")).get("contribution"),
                                        f"rootCauses[{i}].impact.contribution", warnings,
                                        required=False),
        })
    # Largest contribution first; entries without a contribution keep their order, last.
    causes.sort(key=lambda c: (c["contribution_usd"] is None, -(c["contribution_usd"] or 0)))
    return causes


def describe_cause(cause):
    """One line: '<service> in <region>, usage type <u>, account <a> (<name>)'."""
    if not cause:
        return "not given by AWS"
    text = f"{cause['service'] or 'unknown service'} in {cause['region'] or 'unknown region'}"
    if cause["usage_type"]:
        text += f", usage type {cause['usage_type']}"
    if cause["linked_account"]:
        text += f", account {cause['linked_account']}"
        if cause["linked_account_name"] and cause["linked_account_name"] != cause["linked_account"]:
            text += f" ({cause['linked_account_name']})"
    return text


def normalise(message):
    """The Cost Anomaly Detection alert as the framework's anomaly fields.

    Raises Unparsed when the message is not JSON, not an object, or has no
    anomalyId. Any other missing or bad field becomes None (shown as
    "unknown") and is listed in warnings.
    """
    try:
        data = json.loads(message)
    except (TypeError, ValueError) as exc:
        raise Unparsed(f"not JSON ({type(exc).__name__})") from None
    if not isinstance(data, dict):
        raise Unparsed(f"not a JSON object ({type(data).__name__})")
    anomaly_id = _text(data.get("anomalyId"))
    if not anomaly_id:
        raise Unparsed("no anomalyId")

    warnings = []
    if not isinstance(data.get("impact"), dict):
        warnings.append("missing: impact")
    impact = _dict(data.get("impact"))
    score = _dict(data.get("anomalyScore"))
    dimension = _dict(data.get("dimensionKey"))
    dimension_key = _text(dimension.get("key"))
    dimensional_value = _text(data.get("dimensionalValue"))

    causes = _root_causes(data, warnings)
    top = causes[0] if causes else None
    service = top["service"] if top else None
    if not service and dimensional_value and dimension_key in (None, "SERVICE"):
        service = dimensional_value
        warnings.append("service taken from dimensionalValue (no root-cause service)")
    region = top["region"] if top else None

    return {
        "anomaly_id": anomaly_id,
        "account_id": _text(data.get("accountId")),
        "monitor_arn": _text(data.get("monitorArn")),
        "subscription_id": _text(data.get("subscriptionId")),
        "subscription_name": _text(data.get("subscriptionName")),
        "anomaly_start_date": _text(data.get("anomalyStartDate")),
        "anomaly_end_date": _text(data.get("anomalyEndDate")),
        "dimension_key": dimension_key,
        "dimensional_value": dimensional_value,
        "service": service or "unknown",
        "region": region or "unknown",
        "usage_type": top["usage_type"] if top else None,
        "linked_account": top["linked_account"] if top else None,
        "root_cause": describe_cause(top),
        "root_causes": causes,
        "impact_usd": _number(impact.get("totalImpact"), "impact.totalImpact", warnings),
        "actual_spend_usd": _number(impact.get("totalActualSpend"), "impact.totalActualSpend", warnings),
        "expected_spend_usd": _number(impact.get("totalExpectedSpend"), "impact.totalExpectedSpend", warnings),
        "impact_pct": _number(impact.get("totalImpactPercentage"), "impact.totalImpactPercentage", warnings),
        "max_daily_impact_usd": _number(impact.get("maxImpact"), "impact.maxImpact", warnings),
        "score_current": _number(score.get("currentScore"), "anomalyScore.currentScore", warnings),
        "score_max": _number(score.get("maxScore"), "anomalyScore.maxScore", warnings),
        "details_link": _text(data.get("anomalyDetailsLink")),
        "warnings": warnings,
    }


# ------------------------------------------------------------------ email ----

def _bytes(text):
    return len(text.encode("utf-8"))


def shorten(text, max_bytes):
    """text unchanged if it fits in max_bytes (UTF-8), else cut and ended with '…'."""
    if _bytes(text) <= max_bytes:
        return text
    room = max_bytes - _bytes(ELLIPSIS)
    if room < 0:                             # not even "…" fits
        return ""
    cut = text
    while cut and _bytes(cut) > room:
        cut = cut[:-1]
    return cut.rstrip(" -,") + ELLIPSIS      # no dangling space or separator before "…"


def anomaly_subject(rec):
    """'[finops] Cost anomaly: USD x above expected - <service> (<region>)', at most
    SUBJECT_MAX_BYTES. The service name is shortened with '…' so the subject
    always ends with the full '(<region>)'."""
    impact = rec["impact_usd"]
    if impact is None:
        amount = "unknown amount above expected"
    elif impact < 0:
        amount = f"{money(-impact)} below expected"
    else:
        amount = f"{money(impact)} above expected"
    head = f"[finops] Cost anomaly: {amount} - "
    tail = f" ({shorten(rec['region'], REGION_MAX_BYTES)})"
    service = shorten(rec["service"], SUBJECT_MAX_BYTES - _bytes(head) - _bytes(tail))
    return head + service + tail


def anomaly_body(rec, bucket, key):
    actual, expected, pct = rec["actual_spend_usd"], rec["expected_spend_usd"], rec["impact_pct"]
    detail = []
    if actual is not None:
        detail.append(f"actual {actual:,.2f}")
    if expected is not None:
        detail.append(f"expected {expected:,.2f}")
    if pct is not None:
        detail.append(f"{pct:+.2f}%")
    impact_line = money(rec["impact_usd"]) + (f" ({', '.join(detail)})" if detail else "")
    score = ("unknown" if rec["score_current"] is None else f"{rec['score_current']:g}") + \
        ("" if rec["score_max"] is None else f" (max {rec['score_max']:g})")
    lines = [
        "FinOps framework: cost anomaly reported by AWS Cost Anomaly Detection",
        "",
        f"Service:       {rec['service']}",
        f"Region:        {rec['region']}",
        f"Root cause:    {rec['root_cause']}",
        f"Dollar impact: {impact_line}",
        f"Largest daily impact: {money(rec['max_daily_impact_usd'])}",
        f"Period:        {rec['anomaly_start_date'] or 'unknown'} to {rec['anomaly_end_date'] or 'ongoing'}",
        f"Score:         {score}",
        "",
    ]
    if rec["root_causes"]:
        lines.append("All root causes, largest contribution first:")
        for i, cause in enumerate(rec["root_causes"], 1):
            lines.append(f"  {i}. {describe_cause(cause)}: {money(cause['contribution_usd'])}")
        lines.append("")
    if rec["warnings"]:
        lines.append("Fields AWS did not send as expected: " + "; ".join(rec["warnings"]))
        lines.append("")
    lines += [
        f"Anomaly ID:    {rec['anomaly_id']}",
        f"Monitor:       {rec['monitor_arn'] or 'unknown'}",
        f"Subscription:  {rec['subscription_name'] or 'unknown'} ({rec['subscription_id'] or 'unknown'})",
        f"AWS console:   {rec['details_link'] or 'not given'}",
        f"Stored at:     s3://{bucket}/{key}",
        "",
        "The framework takes no action on anomalies. AWS may send further alerts while "
        "the anomaly continues; each one is stored and sent.",
    ]
    return "\n".join(lines)


def unparsed_body(rec, bucket, key):
    raw = rec["raw_message"] if rec["raw_message"] is not None else ""
    preview = raw[:RAW_PREVIEW] + (" [...]" if len(raw) > RAW_PREVIEW else "")
    return "\n".join([
        "FinOps framework: a message on finops-anomaly-raw could not be read as a "
        "Cost Anomaly Detection alert.",
        "",
        f"Reason:        {rec['reason']}",
        f"SNS message:   {rec['sns_message_id']} at {rec['sns_timestamp']}",
        f"SNS subject:   {rec['sns_subject'] or 'none'}",
        f"Stored at:     s3://{bucket}/{key}",
        "",
        f"First {RAW_PREVIEW} characters:",
        preview,
        "",
        "Nothing else was done. If AWS changed its message format, the anomaly "
        "processor needs updating; the full text is in the stored record.",
    ])


# -------------------------------------------------------------- processor ----

class Processor:
    def __init__(self, env, log, sns=None, s3=None, now=None):
        self.env = env
        self.log = log
        self.sns = sns or boto3.client("sns")
        self.s3 = s3 or boto3.client("s3")
        self.now = now

    def handle(self, event):
        records = event.get("Records") if isinstance(event, dict) else None
        sns_records = [r["Sns"] for r in records or []
                       if isinstance(r, dict) and isinstance(r.get("Sns"), dict)]
        counts = {"processed": 0, "unparsed": 0, "ignored": 0}
        if not sns_records:
            counts["ignored"] = 1
            self.log.warning("event_not_sns", event_keys=sorted(event) if isinstance(event, dict) else None)
            return {"component": COMPONENT, **counts, "keys": []}
        keys = []
        for sns in sns_records:
            result, key = self.process(sns)
            counts[result] += 1
            keys.append(key)
        summary = {"component": COMPONENT, **counts, "keys": keys}
        self.log.info("invocation_complete", **summary)
        return summary

    def process(self, sns):
        now = self.now or utc_now()
        message_id = _text(sns.get("MessageId"))
        if not message_id:
            message_id = f"no-message-id-{uuid.uuid4().hex}"
            self.log.warning("sns_message_id_missing", used=message_id)
        ts = parse_sns_time(sns.get("Timestamp"))
        if ts is None:
            self.log.warning("sns_timestamp_unreadable", timestamp=sns.get("Timestamp"))
            ts = now
        raw = sns.get("Message")
        base = {
            "schema_version": SCHEMA_VERSION,
            "processed_at": iso(now),
            "sns_message_id": message_id,
            "sns_timestamp": iso(ts),
            "sns_topic_arn": _text(sns.get("TopicArn")),
            "sns_subject": _text(sns.get("Subject")),
            "raw_message": raw if raw is None or isinstance(raw, str) else json.dumps(raw, default=str),
        }
        try:
            fields = normalise(raw)
        except Unparsed as exc:
            return "unparsed", self._unparsed(base, ts, message_id, str(exc))

        rec = {"record_type": "anomaly", **base, **fields}
        key = (f"{date_prefix('anomalies', ts)}anomaly-{ts:%Y%m%dT%H%M%SZ}-"
               f"{key_part(fields['anomaly_id'])}-{key_part(message_id)}.json")
        self._put(key, rec)
        self.sns.publish(TopicArn=self.env.alerts_topic_arn, Subject=anomaly_subject(rec),
                         Message=anomaly_body(rec, self.env.reports_bucket, key))
        self.log.info("anomaly_processed", anomaly_id=rec["anomaly_id"], sns_message_id=message_id,
                      service=rec["service"], region=rec["region"], impact_usd=rec["impact_usd"],
                      warnings=len(rec["warnings"]), key=key)
        return "processed", key

    def _unparsed(self, base, ts, message_id, reason):
        rec = {"record_type": "anomaly-unparsed", **base, "reason": reason}
        key = f"{date_prefix('anomalies', ts)}unparsed-{ts:%Y%m%dT%H%M%SZ}-{key_part(message_id)}.json"
        self._put(key, rec)
        self.sns.publish(TopicArn=self.env.alerts_topic_arn,
                         Subject="[finops] Unreadable cost anomaly message",
                         Message=unparsed_body(rec, self.env.reports_bucket, key))
        self.log.warning("anomaly_unparsed", reason=reason, sns_message_id=message_id, key=key)
        return key

    def _put(self, key, rec):
        body = json.dumps(rec, default=str, sort_keys=True) + "\n"
        self.s3.put_object(Bucket=self.env.reports_bucket, Key=key, Body=body.encode(),
                           ContentType="application/json")


def handler(event, context):
    request_id = (getattr(context, "aws_request_id", None) or uuid.uuid4().hex)[:12]
    log = get_logger(COMPONENT).bind(request_id=request_id)
    return Processor(Env(), log).handle(event)
