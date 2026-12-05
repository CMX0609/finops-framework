#!/usr/bin/env python3
"""Phase 5 evaluation: capture each scenario session and score it against the ground truth.

Ground truth: scenarios/ground-truth.csv (Plan 6.0_Final Phase 5; design document Section 15).

Subcommands (repository root, AWS_PROFILE=finops, after `aws sso login`):

  python scripts/evaluate.py capture --session s1-dry-run
      Run just before teardown-scenarios.sh, while the scenario stacks still
      exist. Reads the newest estate file (or --estate KEY), every state-table
      record for the estate's resources, the remediation-audit/ records and
      anomalies/ records written since the session started, and the deployed
      Mode, SafetyProfile and Profile. Writes
      docs/evidence/phase5/<session>/capture-<UTC time>.json. Read-only.

  python scripts/evaluate.py optimizer --session s1-dry-run
      Long-run session only. Asks Compute Optimizer for the rightsizing and
      idle recommendations of every EC2 instance that has an optimizer row in
      the ground truth (S1 and S1n), prints the findings and writes
      optimizer-<UTC time>.json. Read-only. Repeat until both have a finding,
      up to the 56-hour cap.

  python scripts/evaluate.py anomalies --session s1-dry-run
      Re-reads anomalies/ from the session's start to now, for an anomaly
      that arrives after the capture (Cost Explorer data can lag by a day).
      Writes anomalies-<UTC time>.json. Read-only.

  python scripts/evaluate.py score
      No AWS calls. Uses the newest capture of every session folder plus any
      optimizer and anomalies files, and writes docs/evidence/phase5/results.md
      and results-pairs.csv: precision and recall over (resource, waste type)
      pairs per session and pooled, outcome per scenario and mode,
      time-to-remediation, recovery rate per waste type and in total, snapshot
      IDs, anomalies and the Compute Optimizer agreement.

Not a pytest test (it reads live AWS), so it lives in scripts/ like
iam_matrix.py. tests/test_evaluate.py covers it with moto and fixtures.
"""
import argparse
import csv
import datetime as dt
import hashlib
import json
import re
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

# Importing finops_common straight from layers/common must not leave a
# __pycache__ there (open issue 27), so bytecode is off before the import.
sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "layers" / "common" / "python"))
from finops_common import constants as c  # noqa: E402
from finops_common import prices  # noqa: E402
from finops_common import settings as fsettings  # noqa: E402

SCHEMA_VERSION = 1
HOME_REGION = "ap-southeast-1"
SCENARIO_REGIONS = ("ap-southeast-1", "us-east-1")
FOUNDATION_STACK = "finops-foundation"
FRAMEWORK_STACK = "finops-framework"
SCENARIO_STACK = "finops-scenarios"
ESTATE_PREFIX = "costs/estate/"
SAMPLE_SUBSCRIPTIONS = frozenset({"finops-m3-sample"})   # D9 live-check sample (open issue 22)
GROUND_TRUTH = REPO / "scenarios" / "ground-truth.csv"
EVIDENCE = REPO / "docs" / "evidence" / "phase5"
SESSION_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")

# ----------------------------------------------------------- ground truth ----

LABELS = ("positive", "negative", "outcome", "anomaly", "optimizer")
SOURCES = ("live", "unit")
KINDS = ("ec2-instance", "ebs-volume", "elastic-ip", "rds-instance", "group")
COLUMNS = ["scenario", "kind", "region", "waste_type", "label", "source", "checks",
           "expect_DRY_RUN", "expect_APPROVAL", "expect_ACTIVE", "note"]

# Observed action codes, built from the remediator's audit records.
ACTION_CODES = frozenset({
    "tag", "stop:auto", "stop:approved", "release:auto", "release:approved",
    "snapshot:auto", "snapshot:approved", "delete-volume", "delete-rds:auto", "delete-rds:approved",
    "request:stop", "request:release", "request:snapshot-and-delete",
    "refused", "failed", "rejected", "request-failed",
})
WORD_EXPECTS = frozenset({"alert", "untouched", "none", "n/a", "tag-same-run", "anomaly", "co"})

# audit "action" -> code. Approved means the decision run (trigger approval-handler) did it.
_TRIGGERED = {"stopped": "stop", "released": "release", "snapshot-started": "snapshot",
              "deleted-with-final-snapshot": "delete-rds"}
_PLAIN = {"tagged": "tag", "volume-deleted": "delete-volume", "refused": "refused",
          "action-failed": "failed", "rejected": "rejected", "request-failed": "request-failed"}
# The action that ends the charge, per waste type (time-to-remediation end point).
END_ACTION = {c.WASTE_EC2_IDLE: "stopped", c.WASTE_RDS_IDLE: "stopped", c.WASTE_UNTAGGED: "tagged",
              c.WASTE_EIP_UNASSOCIATED: "released", c.WASTE_EBS_UNATTACHED: "volume-deleted"}
ESCALATION_END = "deleted-with-final-snapshot"

OPEN_OR_HELD = (c.DETECTED, c.IN_PROGRESS, c.PENDING_APPROVAL, c.REJECTED, c.SNAPSHOT_PENDING,
                c.FAILED, c.EXCLUDED, c.RESOLVED)


class EvaluateError(Exception):
    """Bad input: nothing is written."""


@dataclass(frozen=True)
class Truth:
    scenario: str
    kind: str
    region: str
    waste_type: str
    label: str
    source: str
    checks: tuple
    expect: dict = field(hash=False, compare=False)
    note: str = ""

    @property
    def pair(self):
        return (self.scenario, self.waste_type)


def parse_checks(text):
    """'a=b;c!=d;e>=1;members=X|Y' -> ((key, op, value), ...)."""
    out = []
    for part in [p.strip() for p in (text or "").split(";") if p.strip()]:
        m = re.match(r"^([a-z_]+)(!=|>=|=)(.+)$", part)
        if not m:
            raise EvaluateError(f"bad check {part!r}")
        out.append((m.group(1), m.group(2), m.group(3).strip()))
    return tuple(out)


def expect_codes(text):
    """'request:stop+stop:approved' -> frozenset of codes; words stay words."""
    if text in WORD_EXPECTS:
        return text
    codes = frozenset(p.strip() for p in text.split("+") if p.strip())
    unknown = codes - ACTION_CODES
    if not codes or unknown:
        raise EvaluateError(f"unknown expected outcome {text!r} ({', '.join(sorted(unknown))})")
    return codes


def load_ground_truth(path=GROUND_TRUTH):
    with open(path, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames != COLUMNS:
            raise EvaluateError(f"{path}: columns must be {','.join(COLUMNS)}")
        rows = []
        for n, r in enumerate(reader, start=2):
            where = f"{path.name} line {n}"
            if r["label"] not in LABELS or r["source"] not in SOURCES or r["kind"] not in KINDS:
                raise EvaluateError(f"{where}: bad label, source or kind")
            if r["waste_type"] != "none" and r["waste_type"] not in c.WASTE_TYPES:
                raise EvaluateError(f"{where}: unknown waste type {r['waste_type']!r}")
            if r["label"] == "positive" and r["waste_type"] == "none":
                raise EvaluateError(f"{where}: a positive row needs a waste type")
            expect = {}
            for mode in c.MODES:
                try:
                    expect[mode] = expect_codes(r[f"expect_{mode}"].strip())
                except EvaluateError as err:
                    raise EvaluateError(f"{where}: {err}") from None
            if r["label"] == "negative" and set(expect.values()) != {"none"}:
                raise EvaluateError(f"{where}: a negative row expects none in every mode")
            try:
                checks = parse_checks(r["checks"])
            except EvaluateError as err:
                raise EvaluateError(f"{where}: {err}") from None
            rows.append(Truth(r["scenario"].strip(), r["kind"], r["region"], r["waste_type"], r["label"],
                              r["source"], checks, expect, r["note"].strip()))
    pairs = [t.pair for t in rows if t.label == "positive"]
    if len(pairs) != len(set(pairs)):
        raise EvaluateError(f"{path.name}: a positive pair is listed twice")
    return rows


def file_sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# ---------------------------------------------------------------- helpers ----

def iso(t):
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(text):
    if not text:
        return None
    try:
        return dt.datetime.fromisoformat(str(text).replace("Z", "+00:00")).astimezone(dt.timezone.utc)
    except ValueError:
        return None


def plain(value):
    """DynamoDB Decimals -> int or float, nested."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [plain(v) for v in value]
    return value


def resource_id(arn):
    """vol-0abc from .../volume/vol-0abc, mydb from arn:aws:rds:...:db:mydb (as the remediator)."""
    return arn.rsplit("/", 1)[-1] if "/" in arn else arn.rsplit(":", 1)[-1]


def days_between(start, end):
    day = start.date()
    while day <= end.date():
        yield day
        day += dt.timedelta(days=1)


def minutes(a, b):
    if a is None or b is None:
        return None
    return round((b - a).total_seconds() / 60)


def monthly(record):
    """Monthly cost of a finding from its est_daily_cost_usd (Section 10 formulas)."""
    return prices.monthly_from_daily(record.get("est_daily_cost_usd")) or 0.0


def check_session(name):
    if not SESSION_RE.match(name or ""):
        raise EvaluateError("session must be lowercase letters, digits and '-', e.g. s1-dry-run")
    return name


def write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=1, sort_keys=True, default=str) + "\n", encoding="utf-8")


# ------------------------------------------------------------------- AWS ----

class Aws:
    """Thin wrapper so the tests can replace the CloudFormation and STS parts."""

    def __init__(self, session):
        self.session = session

    def client(self, service, region=HOME_REGION):
        return self.session.client(service, region_name=region)

    def resource(self, service, region=HOME_REGION):
        return self.session.resource(service, region_name=region)

    def outputs(self, stack, region=HOME_REGION):
        resp = self.client("cloudformation", region).describe_stacks(StackName=stack)
        return {o["OutputKey"]: o["OutputValue"] for o in resp["Stacks"][0].get("Outputs", [])}

    def created(self, stack, region):
        """Creation time of a stack, or None when it doesn't exist."""
        from botocore.exceptions import ClientError
        try:
            resp = self.client("cloudformation", region).describe_stacks(StackName=stack)
        except ClientError as err:
            if "does not exist" in str(err):
                return None
            raise
        return iso(resp["Stacks"][0]["CreationTime"])

    def account_id(self):
        return self.client("sts").get_caller_identity()["Account"]


def list_keys(s3, bucket, prefix):
    keys = []
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        keys += [o["Key"] for o in page.get("Contents", [])]
    return keys


def read_json(s3, bucket, key):
    return json.loads(s3.get_object(Bucket=bucket, Key=key)["Body"].read())


def newest_estate_key(s3, bucket):
    keys = sorted(k for k in list_keys(s3, bucket, ESTATE_PREFIX) if k.endswith(".json"))
    if not keys:
        raise EvaluateError(f"no estate file under s3://{bucket}/{ESTATE_PREFIX}")
    return keys[-1]


def scan_table(table):
    items, kwargs = [], {}
    while True:
        resp = table.scan(**kwargs)
        items += resp.get("Items", [])
        if "LastEvaluatedKey" not in resp:
            return [plain(i) for i in items]
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]


def redact(item):
    """A state record without a usable approval token: kept to its first 6
    characters, as the remediator's logs do (token alone can't approve anything,
    but a capture is committed to Git)."""
    if item.get("approval_token"):
        item = {**item, "approval_token": str(item["approval_token"])[:6] + "..."}
    return item


def estate_ids(estate):
    """resource id -> scenario label. RDS storage rows share the instance id and are skipped."""
    out = {}
    for r in estate.get("resources", []):
        if r.get("kind") == "rds-storage":
            continue
        out[r["id"]] = r["scenario"]
    return out


def read_dated(s3, bucket, prefix, start, end, name_filter=None):
    """Objects under prefix/year=/month=/day=/ for every UTC day from start to end."""
    out = []
    for day in days_between(start, end):
        for key in sorted(list_keys(s3, bucket, f"{prefix}/year={day:%Y}/month={day:%m}/day={day:%d}/")):
            name = key.rsplit("/", 1)[-1]
            if name_filter and not name_filter(name):
                continue
            out.append((key, read_json(s3, bucket, key)))
    return out


def read_anomalies(s3, bucket, start, end):
    """Anomaly records in the window. The D9 sample is kept but marked, so it is visible."""
    out = []
    for key, rec in read_dated(s3, bucket, "anomalies", start, end,
                               name_filter=lambda n: n.startswith(("anomaly-", "unparsed-"))):
        when = parse_iso(rec.get("sns_timestamp")) or start
        if when < start:
            continue
        out.append({"key": key, "sample": rec.get("subscription_name") in SAMPLE_SUBSCRIPTIONS,
                    "unparsed": key.rsplit("/", 1)[-1].startswith("unparsed-"), "record": rec})
    return out


# ---------------------------------------------------------------- capture ----

def capture(session_name, aws, now, estate_key=None, out=print):
    check_session(session_name)
    created = {r: aws.created(SCENARIO_STACK, r) for r in SCENARIO_REGIONS}
    if created.get(HOME_REGION) is None:
        raise EvaluateError(f"no {SCENARIO_STACK} stack in {HOME_REGION}: capture runs before "
                            "teardown-scenarios.sh (for a late anomaly use the anomalies subcommand)")
    names = aws.outputs(FOUNDATION_STACK)
    fw = aws.outputs(FRAMEWORK_STACK)
    framework = {k: fw.get(k) for k in ("ModeDeployed", "SafetyProfileDeployed", "ProfileDeployed")}
    if framework["ModeDeployed"] not in c.MODES:
        raise EvaluateError(f"finops-framework output ModeDeployed is {framework['ModeDeployed']!r}")

    s3 = aws.client("s3")
    reports, audit_bucket = names["ReportsBucketName"], names["AuditBucketName"]
    key = estate_key or newest_estate_key(s3, reports)
    estate = read_json(s3, reports, key)
    estate_start = parse_iso(estate.get("created_at"))
    if estate_start is None:
        raise EvaluateError(f"{key}: no created_at")
    starts = [estate_start] + [parse_iso(t) for t in created.values() if t]
    start = min(starts)
    ids = estate_ids(estate)

    records, outside = [], []
    for item in scan_table(aws.resource("dynamodb").Table(names["StateTableName"])):
        item = redact(item)
        rid = resource_id(item["resource_arn"])
        if rid in ids:
            records.append({**item, "scenario": ids[rid]})
        elif (parse_iso(item.get("first_seen")) or dt.datetime.min.replace(tzinfo=dt.timezone.utc)) >= start:
            outside.append(item)

    audits = []
    for akey, rec in read_dated(s3, audit_bucket, "remediation-audit", start, now,
                                name_filter=lambda n: n.endswith(".json")):
        when = parse_iso(rec.get("timestamp"))
        rid = resource_id(rec.get("resource_arn", ""))
        if when is None or when < start or when > now or rid not in ids:
            continue
        audits.append({"key": akey, "scenario": ids[rid], **rec})

    data = {
        "schema_version": SCHEMA_VERSION,
        "session": session_name,
        "captured_at": iso(now),
        "window": {"start": iso(start), "end": iso(now)},
        "scenario_stacks_created": created,
        "framework": framework,
        "estate_key": key,
        "estate": estate,
        "records": sorted(records, key=lambda r: (r["scenario"], r["waste_type"])),
        "outside_estate": outside,
        "audits": sorted(audits, key=lambda a: (a["timestamp"], a["key"])),
        "anomalies": read_anomalies(s3, reports, start, now),
    }
    path = EVIDENCE / session_name / f"capture-{now:%Y%m%dT%H%M%SZ}.json"
    write_json(path, data)

    by_status = defaultdict(int)
    for r in records:
        by_status[r["status"]] += 1
    out(f"Session {session_name}: Mode {framework['ModeDeployed']}, SafetyProfile "
        f"{framework['SafetyProfileDeployed']}, Profile {framework['ProfileDeployed']}")
    out(f"Window {data['window']['start']} to {data['window']['end']}; estate {key} "
        f"(USD {estate.get('total_monthly_usd')} per month, {len(ids)} resources)")
    out(f"Records for estate resources: {len(records)} "
        f"({', '.join(f'{k} {v}' for k, v in sorted(by_status.items())) or 'none'})")
    out(f"Audit records: {len(audits)}; records outside the estate in the window: {len(outside)}; "
        f"anomaly records: {len(data['anomalies'])}")
    out(f"Written: {path.relative_to(REPO)}")
    return path, data


def capture_anomalies(session_name, aws, now, out=print):
    check_session(session_name)
    cap = latest(EVIDENCE / session_name, "capture-")
    if cap is None:
        raise EvaluateError(f"no capture for session {session_name}: run capture first")
    start = parse_iso(json.loads(cap.read_text(encoding="utf-8"))["window"]["start"])
    names = aws.outputs(FOUNDATION_STACK)
    found = read_anomalies(aws.client("s3"), names["ReportsBucketName"], start, now)
    path = EVIDENCE / session_name / f"anomalies-{now:%Y%m%dT%H%M%SZ}.json"
    write_json(path, {"schema_version": SCHEMA_VERSION, "session": session_name, "captured_at": iso(now),
                      "window": {"start": iso(start), "end": iso(now)}, "anomalies": found})
    real = [a for a in found if not a["sample"] and not a["unparsed"]]
    out(f"Anomaly records since {iso(start)}: {len(found)} ({len(real)} real)")
    for a in real:
        r = a["record"]
        out(f"  {r.get('anomaly_id')}  {r.get('service')}  {r.get('region')}  "
            f"impact USD {r.get('impact_usd')}  start {r.get('anomaly_start_date')}")
    out(f"Written: {path.relative_to(REPO)}")
    return path


# -------------------------------------------------------------- optimizer ----

def optimizer_rows(truth):
    return [t for t in truth if t.label == "optimizer"]


def summarise_optimizer(arn_by_label, rightsizing, idle):
    """Per label: rightsizing finding, idle flags and the fields kept as evidence."""
    out = {}
    for label, arn in arn_by_label.items():
        rs = next((r for r in rightsizing if r.get("instanceArn") == arn), None)
        il = next((r for r in idle if r.get("resourceArn") == arn), None)
        out[label] = {
            "arn": arn,
            "finding": rs.get("finding") if rs else None,
            "finding_reasons": rs.get("findingReasonCodes", []) if rs else [],
            "rightsizing_idle": rs.get("idle") if rs else None,
            "current_type": rs.get("currentInstanceType") if rs else None,
            "options": [o.get("instanceType") for o in (rs or {}).get("recommendationOptions", [])],
            "lookback_days": rs.get("lookBackPeriodInDays") if rs else None,
            "last_refresh": str(rs.get("lastRefreshTimestamp")) if rs else None,
            "idle_finding": il.get("finding") if il else None,
        }
    return out


def capture_optimizer(session_name, aws, now, truth, estate_key=None, out=print):
    from botocore.exceptions import ClientError
    check_session(session_name)
    names = aws.outputs(FOUNDATION_STACK)
    s3 = aws.client("s3")
    key = estate_key or newest_estate_key(s3, names["ReportsBucketName"])
    estate = read_json(s3, names["ReportsBucketName"], key)
    account = aws.account_id()
    wanted = {t.scenario for t in optimizer_rows(truth)}
    arn_by_label = {r["scenario"]: f"arn:aws:ec2:{r['region']}:{account}:instance/{r['id']}"
                    for r in estate.get("resources", [])
                    if r.get("kind") == "ec2-instance" and r["scenario"] in wanted}
    if not arn_by_label:
        raise EvaluateError(f"{key} holds none of {', '.join(sorted(wanted))}")
    co = aws.client("compute-optimizer")
    raw, errors = {}, []
    try:
        raw["rightsizing"] = co.get_ec2_instance_recommendations(instanceArns=list(arn_by_label.values()))
    except ClientError as err:
        raw["rightsizing"] = {}
        errors.append(f"GetEC2InstanceRecommendations: {err}")
    try:
        raw["idle"] = co.get_idle_recommendations(resourceArns=list(arn_by_label.values()))
    except ClientError as err:
        raw["idle"] = {}
        errors.append(f"GetIdleRecommendations: {err}")
    for part in raw.values():
        part.pop("ResponseMetadata", None)
    summary = summarise_optimizer(arn_by_label, raw["rightsizing"].get("instanceRecommendations", []),
                                  raw["idle"].get("idleRecommendations", []))
    path = EVIDENCE / session_name / f"optimizer-{now:%Y%m%dT%H%M%SZ}.json"
    write_json(path, {"schema_version": SCHEMA_VERSION, "session": session_name, "captured_at": iso(now),
                      "estate_key": key, "summary": summary, "errors": errors, "raw": raw})
    for label, s in sorted(summary.items()):
        out(f"  {label:<4} rightsizing: {s['finding'] or 'no recommendation yet'}"
            f"{' (' + ', '.join(s['finding_reasons']) + ')' if s['finding_reasons'] else ''}; "
            f"idle API: {s['idle_finding'] or 'not listed'}")
    for e in errors:
        out(f"  error: {e}")
    complete = all(s["finding"] for s in summary.values())
    out("Both instances have a rightsizing finding: capture done." if complete else
        "Not every instance has a finding yet: run again in about 6 hours (cap: 56 hours).")
    out(f"Written: {path.relative_to(REPO)}")
    return path, summary


# ------------------------------------------------------------------ score ----

def codes_from_audits(audits):
    """(alerted, codes) for one pair's audit records."""
    alerted, codes = False, set()
    for a in audits:
        action = a.get("action")
        if action == c.ACTION_ALERT_ONLY:
            alerted = True
        elif action == "approval-requested":
            codes.add(f"request:{a.get('planned_action')}")
        elif action in _TRIGGERED:
            how = "approved" if a.get("trigger") == "approval-handler" else "auto"
            codes.add(f"{_TRIGGERED[action]}:{how}")
        elif action in _PLAIN:
            codes.add(_PLAIN[action])
    return alerted, frozenset(codes)


def check_value(record, key, op, value):
    """One attribute check against a state record. Returns (passed, observed).

    = and != ignore case: Compute Optimizer returns OPTIMIZED although its SDK
    model lists Optimized (seen 2026-12-05), so a case-sensitive != would let an
    UNDERPROVISIONED finding pass the check "co_finding!=Underprovisioned".
    """
    got = record.get(key) if record else None
    shown = "absent" if got is None else str(got).lower() if isinstance(got, bool) else str(got)
    if op == ">=":
        try:
            return float(got) >= float(value), shown
        except (TypeError, ValueError):
            return False, shown
    if op == "!=":
        return shown.lower() != value.lower(), shown
    return shown.lower() == value.lower(), shown


@dataclass
class SessionScore:
    name: str
    mode: str
    capture: dict
    tp: list = field(default_factory=list)
    fn: list = field(default_factory=list)
    fp: list = field(default_factory=list)
    negatives: list = field(default_factory=list)
    pairs: list = field(default_factory=list)
    outcomes: list = field(default_factory=list)
    times: list = field(default_factory=list)
    recovery: dict = field(default_factory=dict)
    snapshots: list = field(default_factory=list)
    anomalies: list = field(default_factory=list)
    optimizer: list = field(default_factory=list)

    @property
    def precision(self):
        flagged = len(self.tp) + len(self.fp)
        return len(self.tp) / flagged if flagged else None

    @property
    def recall(self):
        labelled = len(self.tp) + len(self.fn)
        return len(self.tp) / labelled if labelled else None


STANDARD = fsettings.DEFAULTS


def standard_adds(waste_type, escalation=False):
    """What the STANDARD profile would add to a TEST time (computed, not measured)."""
    if escalation:
        return (f"+{int(STANDARD['RDS_RECHECK_HOURS']) - 1} h re-check window, and escalation only after "
                f"{STANDARD['RDS_ESCALATE_AFTER_STOPS']} stops instead of 1")
    if waste_type == c.WASTE_EC2_IDLE:
        return f"+{int(STANDARD['EC2_OBSERVATION_HOURS']) - 1} h before first_seen ({STANDARD['EC2_OBSERVATION_HOURS']} h window)"
    if waste_type == c.WASTE_RDS_IDLE:
        return f"+{int(STANDARD['RDS_OBSERVATION_HOURS']) - 1} h before first_seen ({STANDARD['RDS_OBSERVATION_HOURS']} h window)"
    if waste_type == c.WASTE_EBS_UNATTACHED:
        return f"+{STANDARD['EBS_GRACE_DAYS']} d grace instead of 1 h before the request"
    if waste_type == c.WASTE_EIP_UNASSOCIATED:
        return f"+{STANDARD['EIP_GRACE_DAYS']} d grace instead of 1 h before the request"
    return "none: fixed on the first remediator run"


def _index(audits, action, start=0):
    """Position of the first audit with this action at or after start. The audit
    list is in (timestamp, key) order, and a run's keys carry its own sequence
    number, so position also orders records written in the same run."""
    for i in range(start, len(audits)):
        if audits[i].get("action") == action:
            return i
    return None


def _ts(audits, i):
    return None if i is None else parse_iso(audits[i].get("timestamp"))


def _decision_index(audits, start):
    for i in range(start, len(audits)):
        a = audits[i]
        if a.get("trigger") == "approval-handler" and a.get("action") not in ("decision-ignored", "rejected"):
            return i
    return None


def time_row(session, truth, record, audits, start, escalation=False):
    """Stages of one remediation, in minutes, from the audit trail."""
    if escalation:
        stopped = _index(audits, "stopped")
        first = _index(audits, c.ACTION_ALERT_ONLY, stopped + 1) if stopped is not None else None
        end_i = _index(audits, ESCALATION_END, first) if first is not None else None
        t0 = _ts(audits, first)
    else:
        first = 0
        t0 = parse_iso(record.get("first_seen")) if record else None
        end_i = _index(audits, END_ACTION.get(truth.waste_type, ""))
    end = _ts(audits, end_i)
    if t0 is None or end is None:
        return None
    req_i = _index(audits, "approval-requested", first)
    if req_i is not None and req_i > end_i:
        req_i = None
    dec_i = _decision_index(audits, req_i + 1) if req_i is not None else None
    if dec_i is not None and dec_i > end_i:
        dec_i = None
    request, decision = _ts(audits, req_i), _ts(audits, dec_i)
    return {
        "session": session.name, "mode": session.mode,
        "scenario": "S4e" if escalation else truth.scenario, "waste_type": truth.waste_type,
        "deploy_to_first_seen_min": None if escalation else minutes(start, t0),
        "first_seen_to_request_min": minutes(t0, request),
        "approval_wait_min": minutes(request, decision),
        "decision_to_done_min": minutes(decision, end),
        "total_min": minutes(t0, end),
        "standard_adds": standard_adds(truth.waste_type, escalation),
        "start_point": "re-alert after the stop" if escalation else "first_seen",
    }


def score_session(name, capture, truth, extra_anomalies=(), optimizer=None):
    mode = capture["framework"]["ModeDeployed"]
    if mode not in c.MODES:
        raise EvaluateError(f"{name}: unknown mode {mode!r}")
    s = SessionScore(name, mode, capture)
    start = parse_iso(capture["window"]["start"])
    end = parse_iso(capture["window"]["end"])
    estate = capture["estate"]
    present = set(estate_ids(estate).values())
    records = {(r["scenario"], r["waste_type"]): r for r in capture["records"]
               if (parse_iso(r.get("first_seen")) or start) <= end}
    audits = defaultdict(list)
    for a in capture["audits"]:
        audits[(a["scenario"], a["waste_type"])].append(a)
    for v in audits.values():
        v.sort(key=lambda a: (a.get("timestamp", ""), a.get("key", "")))

    live = [t for t in truth if t.source == "live"]
    positives = {t.pair: t for t in live if t.label == "positive" and t.scenario in present}

    # --- detection over (resource, waste type) pairs ---
    for pair, t in sorted(positives.items()):
        rec = records.get(pair)
        checks = []
        for key, op, value in t.checks:
            ok, got = check_value(rec, key, op, value)
            checks.append({"check": f"{key}{op}{value}", "observed": got, "passed": ok})
        row = {"session": name, "mode": mode, "scenario": t.scenario, "waste_type": t.waste_type,
               "label": "positive", "flagged": rec is not None,
               "status": rec.get("status") if rec else None,
               "first_seen": rec.get("first_seen") if rec else None,
               "result": "TP" if rec else "FN", "checks": checks}
        (s.tp if rec else s.fn).append(row)
        s.pairs.append(row)
    for pair, rec in sorted(records.items()):
        if pair in positives:
            continue
        row = {"session": name, "mode": mode, "scenario": pair[0], "waste_type": pair[1],
               "label": "not labelled", "flagged": True, "status": rec.get("status"),
               "first_seen": rec.get("first_seen"), "result": "FP", "checks": []}
        s.fp.append(row)
        s.pairs.append(row)
    for t in live:
        if t.label == "negative" and t.scenario in present:
            hits = sorted(w for (sc, w) in records if sc == t.scenario)
            s.negatives.append({"scenario": t.scenario, "records": hits, "passed": not hits})

    # --- outcomes per scenario and mode ---
    for t in live:
        if t.label not in ("positive", "outcome"):
            continue
        exp = t.expect[mode]
        if exp == "n/a":
            continue
        if t.kind == "group":
            members = next((v for k, _, v in t.checks if k == "members"), "").split("|")
            if not all(m in present for m in members):
                continue
            s.outcomes.append(_group_outcome(s, t, exp, members, audits))
            continue
        if t.scenario == "S4e":
            if "S4" not in present:
                continue
            target = ("S4", t.waste_type)
        else:
            if t.scenario not in present:
                continue
            target = t.pair
        alerted, codes = codes_from_audits(audits.get(target, []))
        rec = records.get(target)
        passed = _matches(exp, alerted, codes, subset=t.label == "outcome")
        checks = []
        if t.label == "outcome":
            for key, op, value in t.checks:
                ok, got = check_value(rec, key, op, value)
                checks.append(f"{key}{op}{value}: {got}")
                passed = passed and ok
        s.outcomes.append({
            "session": name, "mode": mode, "scenario": t.scenario, "waste_type": t.waste_type,
            "expected": exp if isinstance(exp, str) else "+".join(sorted(exp)),
            "observed": _describe(alerted, codes), "checks": checks, "passed": passed,
            "status": rec.get("status") if rec else None,
        })
        if t.label == "positive" and codes:
            row = time_row(s, t, rec, audits.get(target, []), start)
            if row:
                s.times.append(row)
        if t.scenario == "S4e" and codes:
            row = time_row(s, t, rec, audits.get(target, []), start, escalation=True)
            if row:
                s.times.append(row)

    # --- recovery rate (R13): per waste type and total, one denominator ---
    total = float(estate.get("total_monthly_usd") or 0)
    removed, not_removed = defaultdict(float), defaultdict(float)
    for pair, t in positives.items():
        rec = records.get(pair)
        if not rec:
            continue
        done = parse_iso(rec.get("remediated_at"))
        if rec.get("status") == c.REMEDIATED and done and start <= done <= end:
            removed[t.waste_type] += float(rec.get("est_monthly_saving_usd") or 0)
        elif t.waste_type != c.WASTE_UNTAGGED and rec.get("status") in OPEN_OR_HELD:
            not_removed[t.waste_type] += monthly(rec)
    waste_types = [w for w in (c.WASTE_EC2_IDLE, c.WASTE_EBS_UNATTACHED, c.WASTE_EIP_UNASSOCIATED,
                               c.WASTE_RDS_IDLE, c.WASTE_UNTAGGED)]
    s.recovery = {
        "estate_key": capture["estate_key"], "estate_monthly_usd": round(total, 4),
        "by_waste_type": [{"waste_type": w, "removed_usd": round(removed[w], 4),
                           "rate_pct": _pct(removed[w], total),
                           "not_removed_usd": round(not_removed[w], 4),
                           "not_removed_pct": _pct(not_removed[w], total)} for w in waste_types],
        "removed_usd": round(sum(removed.values()), 4),
        "rate_pct": _pct(sum(removed.values()), total),
        "not_removed_usd": round(sum(not_removed.values()), 4),
        "not_removed_pct": _pct(sum(not_removed.values()), total),
    }

    # --- snapshot IDs (M5: stored for the final report) ---
    for a in capture["audits"]:
        if a.get("snapshot_id"):
            s.snapshots.append({"session": name, "scenario": a["scenario"], "waste_type": a["waste_type"],
                                "action": a.get("action"), "snapshot_id": a["snapshot_id"],
                                "timestamp": a.get("timestamp")})

    # --- anomalies (S9) ---
    seen = {}
    for a in list(capture.get("anomalies", [])) + list(extra_anomalies):
        if a.get("sample") or a.get("unparsed"):
            continue
        r = a["record"]
        aid = r.get("anomaly_id")
        if aid and (aid not in seen or str(r.get("sns_timestamp")) > str(seen[aid].get("sns_timestamp"))):
            seen[aid] = r
    s.anomalies = [{"anomaly_id": aid, "service": r.get("service"), "region": r.get("region"),
                    "start": r.get("anomaly_start_date"), "impact_usd": r.get("impact_usd"),
                    "root_causes": r.get("root_causes")} for aid, r in sorted(seen.items())]
    for t in live:
        if t.label == "anomaly" and t.expect[mode] == "anomaly" and t.scenario in present:
            s.outcomes.append({"session": name, "mode": mode, "scenario": t.scenario, "waste_type": "anomaly",
                               "expected": "anomaly (may not fire)",
                               "observed": f"{len(s.anomalies)} anomaly(ies)", "checks": [],
                               "passed": bool(s.anomalies), "status": None})

    # --- Compute Optimizer agreement (long run) ---
    for t in live:
        if t.label != "optimizer" or t.expect[mode] != "co" or t.scenario not in present:
            continue
        summary = (optimizer or {}).get("summary", {}).get(t.scenario)
        if not summary or not summary.get("finding"):
            s.optimizer.append({"scenario": t.scenario, "framework": t.waste_type, "finding": None,
                                "idle": None, "agrees": None,
                                "result": "no recommendation by the capture (recorded as absent)"})
            continue
        idle = "Idle" if (str(summary.get("idle_finding")).lower() == "idle"
                          or str(summary.get("rightsizing_idle")).lower() == "true") else "not idle"
        values = {"co_finding": summary["finding"], "co_idle": idle}
        agrees = all(check_value(values, k, op, v)[0] for k, op, v in t.checks)
        s.optimizer.append({"scenario": t.scenario, "framework": t.waste_type, "finding": summary["finding"],
                            "idle": idle, "agrees": agrees,
                            "result": "agrees" if agrees else "disagrees"})
    return s


def _pct(part, total):
    return round(part / total * 100, 1) if total > 0 else None


def _matches(exp, alerted, codes, subset=False):
    if exp == "alert":
        return alerted and not codes
    if exp == "untouched":
        return not alerted and not codes
    if isinstance(exp, frozenset):
        return (exp <= codes) if subset else (alerted and codes == exp)
    return False


def _describe(alerted, codes):
    if not codes:
        return "alert" if alerted else "untouched"
    return ("alert+" if alerted else "") + "+".join(sorted(codes))


def _group_outcome(s, t, exp, members, audits):
    per, runs = [], set()
    passed = True
    for m in members:
        trail = audits.get((m, t.waste_type), [])
        alerted, codes = codes_from_audits(trail)
        per.append(f"{m}: {_describe(alerted, codes)}")
        if exp == "tag-same-run":
            tagged = [a for a in trail if a.get("action") == "tagged"]
            passed = passed and alerted and codes == {"tag"} and bool(tagged)
            runs |= {a.get("run_id") for a in tagged}
        else:
            passed = passed and _matches(exp, alerted, codes)
    if exp == "tag-same-run":
        passed = passed and len(runs) == 1
        per.append(f"tag runs: {', '.join(sorted(r for r in runs if r)) or 'none'}")
    return {"session": s.name, "mode": s.mode, "scenario": t.scenario, "waste_type": t.waste_type,
            "expected": exp, "observed": "; ".join(per), "checks": [], "passed": passed, "status": None}


def latest(folder, prefix):
    files = sorted(Path(folder).glob(f"{prefix}*.json")) if Path(folder).is_dir() else []
    return files[-1] if files else None


def load_sessions(root=EVIDENCE):
    """(name, capture, extra anomalies, optimizer) for every session folder with a capture."""
    out = []
    if not Path(root).is_dir():
        return out
    for folder in sorted(p for p in Path(root).iterdir() if p.is_dir()):
        cap = latest(folder, "capture-")
        if cap is None:
            continue
        capture_doc = json.loads(cap.read_text(encoding="utf-8"))
        extra = []
        for f in sorted(folder.glob("anomalies-*.json")):
            extra += json.loads(f.read_text(encoding="utf-8")).get("anomalies", [])
        opt = latest(folder, "optimizer-")
        out.append((folder.name, capture_doc, extra,
                    json.loads(opt.read_text(encoding="utf-8")) if opt else None, cap.name))
    out.sort(key=lambda x: x[1]["window"]["start"])
    return out


def fmt(value, places=1):
    if value is None:
        return "n/a"
    return f"{value:.{places}f}" if isinstance(value, float) else str(value)


def render(scores, truth, now, gt_path=GROUND_TRUTH, files=()):
    tp = sum(len(s.tp) for s in scores)
    fp = sum(len(s.fp) for s in scores)
    fn = sum(len(s.fn) for s in scores)
    L = [
        "# Phase 5 results",
        "",
        f"Generated {iso(now)} by scripts/evaluate.py score. Ground truth: scenarios/ground-truth.csv, "
        f"SHA-256 {file_sha256(gt_path)}. Captures: {', '.join(files) or 'none'}.",
        "",
        "Precision = correct flagged pairs / all flagged pairs. Recall = correct flagged pairs / all labelled "
        "pairs (Plan 6.0_Final Phase 5). A pair is one resource and one waste type; S8 (moto) is reported "
        "separately, not in these figures.",
        "",
        "## Detection",
        "",
        "| Session | Mode | TP | FP | FN | Precision | Recall | Negative controls clean |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for s in scores:
        clean = sum(1 for n in s.negatives if n["passed"])
        L.append(f"| {s.name} | {s.mode} | {len(s.tp)} | {len(s.fp)} | {len(s.fn)} | "
                 f"{fmt(s.precision, 3)} | {fmt(s.recall, 3)} | {clean} of {len(s.negatives)} |")
    pp = tp / (tp + fp) if tp + fp else None
    pr = tp / (tp + fn) if tp + fn else None
    L += [f"| **Pooled** | | {tp} | {fp} | {fn} | {fmt(pp, 3)} | {fmt(pr, 3)} | |", ""]

    L += ["### Pairs", "", "| Session | Scenario | Waste type | Result | Status at capture | Checks |",
          "| --- | --- | --- | --- | --- | --- |"]
    for s in scores:
        for p in s.pairs:
            checks = "; ".join(f"{ch['check']} ({ch['observed']}) {'pass' if ch['passed'] else 'FAIL'}"
                               for ch in p["checks"])
            L.append(f"| {s.name} | {p['scenario']} | {p['waste_type']} | {p['result']} | "
                     f"{p['status'] or '-'} | {checks or '-'} |")
    L.append("")
    bad = [(s.name, n) for s in scores for n in s.negatives if not n["passed"]]
    L += ["Negative controls with a record: " + (", ".join(f"{name} {n['scenario']} ({', '.join(n['records'])})"
                                                       for name, n in bad) or "none") + ".", ""]
    unit = [t for t in truth if t.source == "unit"]
    if unit:
        L += ["### Unit-test scenarios (moto, outside the live figures)", ""]
        L += [f"- {t.scenario} [{t.waste_type}]: {t.note}" for t in unit]
        L.append("")

    L += ["## Outcomes by mode", "", "| Session | Mode | Scenario | Waste type | Expected | Observed | Checks | Pass |",
          "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for s in scores:
        for o in s.outcomes:
            L.append(f"| {s.name} | {s.mode} | {o['scenario']} | {o['waste_type']} | {o['expected']} | "
                     f"{o['observed']} | {'; '.join(o['checks']) or '-'} | {'yes' if o['passed'] else 'NO'} |")
    L.append("")

    L += ["## Time-to-remediation (TEST profile, measured)", "",
          "Minutes. first_seen to the audit record of the action that ended the charge, split into the wait "
          "before the request (grace or the next run), the approval wait (a person) and the action. The last "
          "column is computed from the STANDARD parameters, not measured; STANDARD also runs daily (scanners "
          "01:00, remediator 01:30) instead of hourly, and approval links last 72 h instead of 1 h (D8).", "",
          "| Session | Mode | Scenario | Waste type | Deploy to first_seen | To request | Approval wait | "
          "Decision to done | Total | STANDARD would add (computed) |",
          "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for s in scores:
        for t in s.times:
            L.append(f"| {s.name} | {s.mode} | {t['scenario']} | {t['waste_type']} | "
                     f"{fmt(t['deploy_to_first_seen_min'])} | {fmt(t['first_seen_to_request_min'])} | "
                     f"{fmt(t['approval_wait_min'])} | {fmt(t['decision_to_done_min'])} | {fmt(t['total_min'])} | "
                     f"{t['standard_adds']} |")
    L.append("")

    L += ["## Recovery rate (R13)", "",
          "Monthly cost of waste removed by completed actions in the session / monthly cost of the whole "
          "scenario estate before the framework ran (one denominator, so the waste types add up to the "
          "total). Untagged findings remove no cost (Section 10), so they count 0 in both columns. Not removed: "
          "detected waste that did not end REMEDIATED (alert-only, excluded, open, or removed by the operator). "
          "The estate is built mostly from waste, so the rate is far higher than in a real account.", ""]
    for s in scores:
        r = s.recovery
        L += [f"### {s.name} ({s.mode}), estate USD {fmt(r['estate_monthly_usd'], 2)} per month "
              f"({r['estate_key']})", "",
              "| Waste type | Removed (USD/month) | Recovery % | Not removed (USD/month) | Not removed % |",
              "| --- | --- | --- | --- | --- |"]
        for w in r["by_waste_type"]:
            L.append(f"| {w['waste_type']} | {fmt(w['removed_usd'], 2)} | {fmt(w['rate_pct'])} | "
                     f"{fmt(w['not_removed_usd'], 2)} | {fmt(w['not_removed_pct'])} |")
        L += [f"| **Total** | {fmt(r['removed_usd'], 2)} | {fmt(r['rate_pct'])} | "
              f"{fmt(r['not_removed_usd'], 2)} | {fmt(r['not_removed_pct'])} |", ""]

    L += ["## Snapshot IDs", "", "| Session | Scenario | Waste type | Action | Snapshot | Time |",
          "| --- | --- | --- | --- | --- | --- |"]
    for s in scores:
        for sn in s.snapshots:
            L.append(f"| {s.name} | {sn['scenario']} | {sn['waste_type']} | {sn['action']} | "
                     f"{sn['snapshot_id']} | {sn['timestamp']} |")
    L.append("")

    L += ["## Cost anomalies (S9)", ""]
    for s in scores:
        for a in s.anomalies:
            L.append(f"- {s.name}: {a['anomaly_id']} {a['service']} {a['region']}, start {a['start']}, "
                     f"impact USD {a['impact_usd']}")
    if not any(s.anomalies for s in scores):
        L.append("- No cost anomaly recorded in any session window.")
    L.append("")

    L += ["## Compute Optimizer agreement (long run)", "",
          "| Session | Scenario | Framework | Rightsizing finding | Idle | Result |", "| --- | --- | --- | --- | --- | --- |"]
    for s in scores:
        for o in s.optimizer:
            L.append(f"| {s.name} | {o['scenario']} | {o['framework']} | {o['finding'] or '-'} | "
                     f"{o['idle'] or '-'} | {o['result']} |")
    L.append("")

    outside = [(s.name, r) for s in scores for r in s.capture.get("outside_estate", [])]
    L += ["## Records outside the estate in a session window (listed, not scored)", ""]
    L += [f"- {name}: {r.get('resource_arn')} [{r.get('waste_type')}] {r.get('status')} first_seen "
          f"{r.get('first_seen')}" for name, r in outside] or ["- None."]
    L.append("")
    return "\n".join(L)


def write_pairs_csv(scores, path):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["session", "mode", "scenario", "waste_type", "label", "result", "status", "first_seen",
                    "checks"])
        for s in scores:
            for p in s.pairs:
                w.writerow([s.name, s.mode, p["scenario"], p["waste_type"], p["label"], p["result"],
                            p["status"] or "", p["first_seen"] or "",
                            "; ".join(f"{ch['check']}={'pass' if ch['passed'] else 'FAIL'}" for ch in p["checks"])])


def score(now, root=EVIDENCE, gt_path=GROUND_TRUTH, out=print):
    truth = load_ground_truth(gt_path)
    sessions = load_sessions(root)
    if not sessions:
        raise EvaluateError(f"no captures under {root}")
    scores = [score_session(name, cap, truth, extra, opt) for name, cap, extra, opt, _ in sessions]
    files = [f"{name}/{fname}" for name, _, _, _, fname in sessions]
    md = Path(root) / "results.md"
    md.write_text(render(scores, truth, now, gt_path, files) + "\n", encoding="utf-8")
    write_pairs_csv(scores, Path(root) / "results-pairs.csv")
    for s in scores:
        out(f"{s.name} ({s.mode}): TP {len(s.tp)} FP {len(s.fp)} FN {len(s.fn)}, precision "
            f"{fmt(s.precision, 3)}, recall {fmt(s.recall, 3)}, outcomes "
            f"{sum(o['passed'] for o in s.outcomes)} of {len(s.outcomes)} as expected, recovery "
            f"{fmt(s.recovery['rate_pct'])}%")
    out(f"Written: {md.relative_to(REPO) if md.is_relative_to(REPO) else md} and results-pairs.csv")
    return scores


# ------------------------------------------------------------------- main ----

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("capture", help="save one session's records before teardown")
    p.add_argument("--session", required=True)
    p.add_argument("--estate", help="estate key (default: the newest under costs/estate/)")
    p = sub.add_parser("optimizer", help="save Compute Optimizer's view of S1 and S1n")
    p.add_argument("--session", required=True)
    p.add_argument("--estate", help="estate key (default: the newest under costs/estate/)")
    p = sub.add_parser("anomalies", help="re-read anomalies/ for a captured session")
    p.add_argument("--session", required=True)
    sub.add_parser("score", help="write results.md and results-pairs.csv (no AWS calls)")
    args = ap.parse_args(argv)
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    try:
        if args.cmd == "score":
            score(now)
            return 0
        import boto3
        aws = Aws(boto3.session.Session())
        if args.cmd == "capture":
            capture(args.session, aws, now, args.estate)
        elif args.cmd == "optimizer":
            capture_optimizer(args.session, aws, now, load_ground_truth(), args.estate)
        else:
            capture_anomalies(args.session, aws, now)
    except EvaluateError as err:
        print(f"ERROR: {err}. Nothing written.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
