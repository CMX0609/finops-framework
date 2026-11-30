"""finops-reporter (Plan 6.0_Final, Phase 4, Step 4.3; design document 14.3).

Runs every Monday at 02:00 (Asia/Kuala_Lumpur), or when invoked by hand. One
run, in order:

  1. Costs.      One Cost Explorer GetCostAndUsage request (more only if AWS
                 pages the answer): the 90 days before today, DAILY,
                 UnblendedCost, grouped by SERVICE, RECORD_TYPE Usage only so
                 credits don't cancel the spend line. Saved to costs/.
  2. Findings.   status-index queried once per status: open waste, removed
                 waste (savings, cumulative by remediated_at), EXCLUDED as
                 history (open issue 11), counts.
  3. Anomalies.  anomalies/ read and grouped by anomaly_id, latest record of
                 each; the D9 sample subscription left out (open issue 22).
  4. Recovery.   The newest costs/estate/ file gives the scenario estate's
                 monthly cost (design document 14.5). Without one: n/a.
  5. dashboard/data.json, Cache-Control no-store.
  6. Weekly summary email to finops-alerts, built from the same object as
     data.json, so every figure in it matches the dashboard.

Any failure raises before anything later is written, so a half-built report
is never published and finops-reporter-errors fires. The reporter reads and
reports only: it has no write permission on any resource.
"""
import datetime as dt
import json
import os
import uuid
from collections import defaultdict

import boto3

from finops_common import constants as c
from finops_common import prices
from finops_common.log import get_logger
from finops_common.settings import load_settings
from finops_common.state import StateStore, iso, parse_iso, utc_now
from finops_common.text import sns_subject

COMPONENT = "reporter"
SCHEMA_VERSION = 1
SPEND_DAYS = 90
TOP_SERVICES = 8
ANOMALY_KEY_LIMIT = 1000                      # newest anomaly records read per run
SAMPLE_SUBSCRIPTIONS = frozenset({"finops-m3-sample"})   # D9 live-check sample (open issue 22)
ESTATE_PREFIX = "costs/estate/"
DATA_KEY = "dashboard/data.json"
CE_REGION = "us-east-1"                       # Cost Explorer endpoint
CE_FILTER = {"Dimensions": {"Key": "RECORD_TYPE", "Values": ["Usage"]}}

# Waste that is still there: every status a finding can hold before it is
# removed or ends, except EXCLUDED (history) and RESOLVED (gone by itself).
OPEN_STATUSES = (c.DETECTED, c.IN_PROGRESS, c.PENDING_APPROVAL, c.REJECTED,
                 c.SNAPSHOT_PENDING, c.FAILED)
ALL_STATUSES = OPEN_STATUSES + (c.REMEDIATED, c.EXCLUDED, c.RESOLVED)
WASTE_ORDER = (c.WASTE_EC2_IDLE, c.WASTE_EBS_UNATTACHED, c.WASTE_EIP_UNASSOCIATED,
               c.WASTE_RDS_IDLE, c.WASTE_UNTAGGED)


class Env:
    """Resource names from the function's environment (template.yaml)."""

    def __init__(self, env=None):
        env = os.environ if env is None else env
        self.reports_bucket = env["REPORTS_BUCKET"]
        self.alerts_topic_arn = env["ALERTS_TOPIC_ARN"]
        self.state_table_name = env["STATE_TABLE_NAME"]
        self.dashboard_url = (env.get("DASHBOARD_URL") or "none").strip() or "none"


# ---------------------------------------------------------------- helpers ----

def money(value):
    """Round a dollar figure for data.json and the email (2 places)."""
    return round(float(value or 0), 2)


def series_value(value):
    return round(float(value or 0), 4)


def date_prefix(prefix, now):
    return f"{prefix}/year={now:%Y}/month={now:%m}/day={now:%d}/"


def monthly_cost(record):
    """Estimated monthly cost of a finding, as the remediator computes it: an
    untagged finding carries its resource's own cost as untagged_daily_cost_usd."""
    daily = record.get("est_daily_cost_usd")
    if record.get("waste_type") == c.WASTE_UNTAGGED:
        daily = record.get("untagged_daily_cost_usd", daily)
    return prices.monthly_from_daily(daily) or 0.0


def saving(record):
    return float(record.get("est_monthly_saving_usd") or 0)


def _day(text):
    """'2026-11-27T10:24:08Z' -> '2026-11-27'; None if unreadable."""
    try:
        return parse_iso(text).date().isoformat()
    except (TypeError, ValueError, AttributeError):
        return None


def _after(text, start):
    """True when the ISO time text is at or after the datetime start."""
    try:
        return parse_iso(text) >= start
    except (TypeError, ValueError, AttributeError):
        return False


# ------------------------------------------------------------------ costs ----

def cost_request(today):
    """GetCostAndUsage arguments: the SPEND_DAYS days before today (End is exclusive)."""
    return {
        "TimePeriod": {"Start": (today - dt.timedelta(days=SPEND_DAYS)).isoformat(),
                       "End": today.isoformat()},
        "Granularity": "DAILY",
        "Metrics": ["UnblendedCost"],
        "GroupBy": [{"Type": "DIMENSION", "Key": "SERVICE"}],
        "Filter": CE_FILTER,
    }


def fetch_costs(ce, request):
    """Every page of the answer. Each page is one Cost Explorer request."""
    pages, token = [], None
    while True:
        kwargs = dict(request, NextPageToken=token) if token else dict(request)
        resp = ce.get_cost_and_usage(**kwargs)
        resp.pop("ResponseMetadata", None)
        pages.append(resp)
        token = resp.get("NextPageToken")
        if not token:
            return pages


def spend_series(pages):
    """Daily spend: the top TOP_SERVICES services by total, the rest as Other."""
    by_day = defaultdict(lambda: defaultdict(float))
    for page in pages:
        for result in page.get("ResultsByTime", []):
            day = result["TimePeriod"]["Start"]
            by_day[day]                                   # a day with no groups still counts
            for group in result.get("Groups", []):
                name = group["Keys"][0]
                amount = float(group["Metrics"]["UnblendedCost"]["Amount"])
                by_day[day][name] += amount
    dates = sorted(by_day)
    totals = defaultdict(float)
    for day in dates:
        for name, amount in by_day[day].items():
            totals[name] += amount
    ranked = sorted(totals, key=lambda n: (-totals[n], n))
    top, rest = ranked[:TOP_SERVICES], ranked[TOP_SERVICES:]
    services = [{"name": n, "total_usd": money(totals[n]),
                 "values": [series_value(by_day[d].get(n, 0)) for d in dates]} for n in top]
    if rest:
        services.append({"name": "Other", "total_usd": money(sum(totals[n] for n in rest)),
                         "values": [series_value(sum(by_day[d].get(n, 0) for n in rest)) for d in dates]})
    daily = [sum(by_day[d].values()) for d in dates]
    return {
        "source": "Cost Explorer UnblendedCost, RECORD_TYPE Usage (before credits)",
        "dates": dates,
        "services": services,
        "daily_total": [series_value(v) for v in daily],
        "period_total_usd": money(sum(daily)),
        "last_7_days_usd": money(sum(daily[-7:])),
        "last_30_days_usd": money(sum(daily[-30:])),
    }


# --------------------------------------------------------------- findings ----

def summarise_findings(records_by_status):
    """Open, removed and excluded waste by type, cumulative savings and counts."""
    cat = {w: {"waste_type": w, "open_count": 0, "open_monthly_usd": 0.0,
               "removed_count": 0, "removed_monthly_usd": 0.0,
               "excluded_count": 0, "excluded_monthly_usd": 0.0} for w in WASTE_ORDER}

    def row(waste):
        return cat.setdefault(waste, {"waste_type": waste, "open_count": 0, "open_monthly_usd": 0.0,
                                      "removed_count": 0, "removed_monthly_usd": 0.0,
                                      "excluded_count": 0, "excluded_monthly_usd": 0.0})

    for status in OPEN_STATUSES:
        for r in records_by_status.get(status, []):
            x = row(r.get("waste_type"))
            x["open_count"] += 1
            x["open_monthly_usd"] += monthly_cost(r)
    by_day = defaultdict(float)
    for r in records_by_status.get(c.REMEDIATED, []):
        x = row(r.get("waste_type"))
        x["removed_count"] += 1
        x["removed_monthly_usd"] += saving(r)
        day = _day(r.get("remediated_at")) or _day(r.get("last_seen")) or "unknown"
        by_day[day] += saving(r)
    for r in records_by_status.get(c.EXCLUDED, []):
        x = row(r.get("waste_type"))
        x["excluded_count"] += 1
        x["excluded_monthly_usd"] += monthly_cost(r)

    rows = list(cat.values())
    for x in rows:
        for k in ("open_monthly_usd", "removed_monthly_usd", "excluded_monthly_usd"):
            x[k] = money(x[k])

    dates, cumulative, running = [], [], 0.0
    for day in sorted(by_day):
        running += by_day[day]
        dates.append(day)
        cumulative.append(money(running))

    def total(kind):
        return {"count": sum(x[f"{kind}_count"] for x in rows),
                "monthly_usd": money(sum(x[f"{kind}_monthly_usd"] for x in rows))}

    return {
        "waste_by_category": rows,
        "open": total("open"),
        "removed": total("removed"),
        "excluded": total("excluded"),
        "savings": {"dates": dates, "cumulative_monthly_usd": cumulative,
                    "total_monthly_usd": money(running)},
        "counts": {s: len(records_by_status.get(s, [])) for s in ALL_STATUSES},
    }


# -------------------------------------------------------------- anomalies ----

def list_keys(s3, bucket, prefix):
    keys = []
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        keys.extend(o["Key"] for o in page.get("Contents", []))
    return keys


def read_json(s3, bucket, key):
    return json.loads(s3.get_object(Bucket=bucket, Key=key)["Body"].read())


def summarise_anomalies(s3, bucket, log):
    """Distinct anomalies by anomaly_id (latest record of each), sample left out."""
    keys = list_keys(s3, bucket, "anomalies/")
    anomaly_keys = sorted((k for k in keys if k.rsplit("/", 1)[-1].startswith("anomaly-")), reverse=True)
    unparsed = sum(1 for k in keys if k.rsplit("/", 1)[-1].startswith("unparsed-"))
    truncated = len(anomaly_keys) > ANOMALY_KEY_LIMIT
    latest, alerts, samples = {}, defaultdict(int), 0
    for key in anomaly_keys[:ANOMALY_KEY_LIMIT]:
        rec = read_json(s3, bucket, key)
        if rec.get("subscription_name") in SAMPLE_SUBSCRIPTIONS:
            samples += 1
            continue
        aid = rec.get("anomaly_id")
        if not aid:
            continue
        alerts[aid] += 1
        if aid not in latest or str(rec.get("sns_timestamp")) > str(latest[aid].get("sns_timestamp")):
            latest[aid] = rec
    items = [{
        "anomaly_id": aid,
        "start": rec.get("anomaly_start_date"),
        "end": rec.get("anomaly_end_date"),
        "service": rec.get("service"),
        "region": rec.get("region"),
        "impact_usd": rec.get("impact_usd"),
        "max_daily_impact_usd": rec.get("max_daily_impact_usd"),
        "alerts": alerts[aid],
        "last_alert": rec.get("sns_timestamp"),
    } for aid, rec in latest.items()]
    items.sort(key=lambda a: (str(a["start"] or ""), a["anomaly_id"]))
    if truncated:
        log.warning("anomaly_keys_truncated", total=len(anomaly_keys), read=ANOMALY_KEY_LIMIT)
    return {"count": len(items), "unparsed": unparsed, "samples_excluded": samples,
            "truncated": truncated, "items": items}


# --------------------------------------------------------------- recovery ----

def newest_estate(s3, bucket):
    keys = sorted(k for k in list_keys(s3, bucket, ESTATE_PREFIX) if k.endswith(".json"))
    if not keys:
        return None, None
    return keys[-1], read_json(s3, bucket, keys[-1])


def recovery(records_by_status, estate_key, estate):
    """R13 recovery rate (design document 14.5): waste removed since the estate
    was recorded ÷ the estate's monthly cost. n/a without a usable estate."""
    out = {"available": False, "rate_pct": None, "removed_monthly_usd": None,
           "estate_monthly_usd": None, "estate_created_at": None, "estate_key": estate_key,
           "not_removed_pct": None, "not_removed_monthly_usd": None, "reason": None}
    if estate is None:
        out["reason"] = "no scenario estate recorded"
        return out
    try:
        start = parse_iso(estate["created_at"])
        total = float(estate["total_monthly_usd"])
    except (KeyError, TypeError, ValueError, AttributeError):
        out["reason"] = "scenario estate file unreadable"
        return out
    out["estate_created_at"] = iso(start)
    out["estate_monthly_usd"] = money(total)
    if total <= 0:
        out["reason"] = "scenario estate has no cost"
        return out
    removed = sum(saving(r) for r in records_by_status.get(c.REMEDIATED, [])
                  if _after(r.get("remediated_at"), start))
    not_removed = sum(monthly_cost(r) for s in OPEN_STATUSES + (c.EXCLUDED,)
                      for r in records_by_status.get(s, []) if _after(r.get("first_seen"), start))
    out.update(available=True,
               removed_monthly_usd=money(removed),
               rate_pct=round(removed / total * 100, 1),
               not_removed_monthly_usd=money(not_removed),
               not_removed_pct=round(not_removed / total * 100, 1))
    return out


# ------------------------------------------------------------------ email ----

def summary_subject(data):
    return sns_subject(f"[finops] Weekly summary - {data['generated_at'][:10]}")


def summary_body(data):
    sp, op, rm, ex = data["spend"], data["open"], data["removed"], data["excluded"]
    rc, an = data["recovery"], data["anomalies"]
    url = data["dashboard_url"]
    lines = [
        f"FinOps framework weekly summary, run {data['run_id']} at {data['generated_at']}",
        f"Mode: {data['mode']}   Safety profile: {data['safety_profile']}   Profile: {data['profile']}",
        f"Dashboard: {url if url != 'none' else 'not deployed in this region'}",
        "",
        "Spend (Cost Explorer, usage only, before credits)",
        f"  Last 7 days:   USD {sp['last_7_days_usd']:.2f}",
        f"  Last 30 days:  USD {sp['last_30_days_usd']:.2f}",
        f"  {len(sp['dates'])} days:       USD {sp['period_total_usd']:.2f}",
    ]
    for svc in sp["services"][:3]:
        lines.append(f"  {svc['name']}: USD {svc['total_usd']:.2f}")
    lines += [
        "",
        f"Waste still open: {op['count']} finding(s), est. USD {op['monthly_usd']:.2f} per month",
        f"Waste removed:    {rm['count']} finding(s), est. saving USD {rm['monthly_usd']:.2f} per month",
        f"Excluded (history, finops-exclude=true): {ex['count']} finding(s), USD {ex['monthly_usd']:.2f} per month",
    ]
    for x in data["waste_by_category"]:
        if x["open_count"] or x["removed_count"] or x["excluded_count"]:
            lines.append(f"  {x['waste_type']}: open {x['open_count']} (USD {x['open_monthly_usd']:.2f}), "
                         f"removed {x['removed_count']} (USD {x['removed_monthly_usd']:.2f}), "
                         f"excluded {x['excluded_count']}")
    lines.append("")
    if rc["available"]:
        lines += [
            f"Recovery rate: {rc['rate_pct']:.1f}% (USD {rc['removed_monthly_usd']:.2f} removed of a scenario "
            f"estate of USD {rc['estate_monthly_usd']:.2f} per month, recorded {rc['estate_created_at']})",
            f"Detected but not removed: {rc['not_removed_pct']:.1f}% (USD {rc['not_removed_monthly_usd']:.2f})",
        ]
    else:
        lines.append(f"Recovery rate: n/a ({rc['reason']})")
    lines += [
        "",
        f"Cost anomalies: {an['count']} distinct"
        + (f", unreadable messages {an['unparsed']}" if an["unparsed"] else "")
        + (" (only the newest records were read)" if an["truncated"] else ""),
    ]
    for a in an["items"][-5:]:
        impact = "unknown" if a["impact_usd"] is None else f"USD {float(a['impact_usd']):.2f}"
        lines.append(f"  {a['start'] or '?'}  {a['service']} ({a['region']})  impact {impact}")
    counts = ", ".join(f"{s} {n}" for s, n in data["counts"].items())
    lines += [
        "",
        f"Records by status: {counts}",
        "",
        f"Costs and savings are estimates from the static price table dated {data['price_table_date']}.",
        "A removed untagged finding is not raised again if its CostCenter tag is removed later.",
    ]
    return "\n".join(lines)


# --------------------------------------------------------------- reporter ----

class Reporter:
    def __init__(self, settings, env, log, store=None, ce=None, s3=None, sns=None, now=None, run_id=None):
        self.s = settings
        self.env = env
        self.log = log
        self.store = store or StateStore(env.state_table_name, log)
        self.ce = ce or boto3.client("ce", region_name=CE_REGION)
        self.s3 = s3 or boto3.client("s3")
        self.sns = sns or boto3.client("sns")
        self.now = now or utc_now()
        self.run_id = run_id or str(uuid.uuid4())[:12]

    def run(self):
        bucket = self.env.reports_bucket
        # 1. Costs
        request = cost_request(self.now.date())
        pages = fetch_costs(self.ce, request)
        costs_key = (f"{date_prefix('costs', self.now)}ce-{self.now:%Y%m%dT%H%M%SZ}-{self.run_id}.json")
        self._put(costs_key, {"schema_version": SCHEMA_VERSION, "run_id": self.run_id,
                              "retrieved_at": iso(self.now), "request": request, "pages": pages},
                  cache=None)
        self.log.info("costs_saved", key=costs_key, pages=len(pages))
        # 2. Findings
        records = {s: self.store.query_status(s) for s in ALL_STATUSES}
        findings = summarise_findings(records)
        # 3. Anomalies
        anomalies = summarise_anomalies(self.s3, bucket, self.log)
        # 4. Recovery
        estate_key, estate = newest_estate(self.s3, bucket)
        rec = recovery(records, estate_key, estate)
        # 5. data.json
        data = {
            "schema_version": SCHEMA_VERSION,
            "generated_at": iso(self.now),
            "run_id": self.run_id,
            "mode": self.s.mode,
            "safety_profile": self.s.safety_profile,
            "profile": self.s.profile,
            "allow_auto_destructive": self.s.allow_auto_destructive,
            "price_table_date": prices.PRICE_DATE,
            "dashboard_url": self.env.dashboard_url,
            "costs_key": costs_key,
            "spend": spend_series(pages),
            **findings,
            "recovery": rec,
            "anomalies": anomalies,
        }
        self._put(DATA_KEY, data, cache="no-store")
        self.log.info("data_written", key=DATA_KEY, open=data["open"]["count"],
                      removed=data["removed"]["count"], anomalies=anomalies["count"],
                      recovery_pct=rec["rate_pct"])
        # 6. Email, from the same object
        self.sns.publish(TopicArn=self.env.alerts_topic_arn, Subject=summary_subject(data),
                         Message=summary_body(data))
        self.log.info("summary_sent", subject=summary_subject(data))
        summary = {"component": COMPONENT, "run_id": self.run_id, "costs_key": costs_key,
                   "data_key": DATA_KEY, "open": data["open"], "removed": data["removed"],
                   "anomalies": anomalies["count"], "recovery_pct": rec["rate_pct"]}
        self.log.info("run_complete", **summary)
        return summary

    def _put(self, key, obj, cache):
        kwargs = {"Bucket": self.env.reports_bucket, "Key": key,
                  "Body": (json.dumps(obj, default=str, sort_keys=True) + "\n").encode(),
                  "ContentType": "application/json"}
        if cache:
            kwargs["CacheControl"] = cache
        self.s3.put_object(**kwargs)


def handler(event, context):
    request_id = (getattr(context, "aws_request_id", None) or uuid.uuid4().hex)[:12]
    log = get_logger(COMPONENT).bind(request_id=request_id)
    source = event.get("source") if isinstance(event, dict) else None
    log.info("run_start", source=source or "manual")
    return Reporter(load_settings(os.environ), Env(), log).run()
