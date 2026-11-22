"""finops-scanner-rds: detects idle RDS instances (waste type rds-idle).

Read-only (Plan 6.0_Final, Phase 2). For every DB instance in every scanned region:

* status is read first. stopped, stopping or deleting gives CLEAR (inactive).
  A deleted instance is no longer listed, so reconcile_missing() resolves its
  DETECTED record (clean regions only). Any status other than available
  (starting, modifying, backing-up ...) gives UNKNOWN.
* an available instance is judged over RdsObservationHours: maximum
  DatabaseConnections of 0 and average CPUUtilization under CpuThreshold gives
  MATCH, otherwise CLEAR. Missing or sparse metric data gives UNKNOWN. The
  instance must have existed for the whole window.
* restart rule: when an instance the framework stopped (record REMEDIATED) is
  available again, the scanner sets restarted_at once and then judges it over
  RdsRecheckHours only, counted from restarted_at. Still idle moves the record
  back to DETECTED with stop_cycles + 1, whether AWS restarted it after 7 days
  or someone started it. Busy moves it to RESOLVED.
* finops-exclude=true is passed on, so the record becomes EXCLUDED.
"""
import datetime as dt
from collections import Counter

from finops_common import constants as c
from finops_common import prices
from finops_common.log import get_logger
from finops_common.regions import client, for_each_region, resolve_regions
from finops_common.settings import load_settings
from finops_common.state import Observation, StateStore, iso, parse_iso, utc_now

COMPONENT = "scanner-rds"
INACTIVE_STATUSES = frozenset({"stopped", "stopping", "deleting"})
MIN_COVERAGE = 0.5  # same rule as the EC2 scanner (design document 13.1)


def metric_period(window_hours):
    return 300 if window_hours <= 24 else 3600


def rds_metrics(cw, db_id, start, end, period):
    """(max DatabaseConnections, average CPU, CPU datapoints) over [start, end]."""
    def query(qid, name, stat):
        return {"Id": qid, "ReturnData": True, "MetricStat": {
            "Metric": {"Namespace": "AWS/RDS", "MetricName": name,
                       "Dimensions": [{"Name": "DBInstanceIdentifier", "Value": db_id}]},
            "Period": period, "Stat": stat}}

    values = {"conn": [], "cpu": []}
    token = None
    while True:
        kwargs = {"MetricDataQueries": [query("conn", "DatabaseConnections", "Maximum"),
                                        query("cpu", "CPUUtilization", "Average")],
                  "StartTime": start, "EndTime": end, "ScanBy": "TimestampAscending"}
        if token:
            kwargs["NextToken"] = token
        resp = cw.get_metric_data(**kwargs)
        for result in resp.get("MetricDataResults", []):
            values[result["Id"]].extend(result.get("Values", []))
        token = resp.get("NextToken")
        if not token:
            break
    conn = max(values["conn"]) if values["conn"] else None
    cpu = sum(values["cpu"]) / len(values["cpu"]) if values["cpu"] else None
    return conn, cpu, len(values["cpu"])


def describe_region(region):
    rds = client("rds", region)
    dbs = []
    for page in rds.get_paginator("describe_db_instances").paginate():
        dbs.extend(page["DBInstances"])
    return dbs


def evaluate(db, region, settings, now, metrics_fn, remediated=None):
    """Returns (Observation, mark_restarted). remediated is the REMEDIATED record, if any."""
    arn = db["DBInstanceArn"]
    tags = {t["Key"]: t["Value"] for t in db.get("TagList", [])}
    status = db["DBInstanceStatus"]
    common = dict(
        resource_arn=arn,
        waste_type=c.WASTE_RDS_IDLE,
        resource_type=c.RESOURCE_RDS_INSTANCE,
        region=region,
        excluded=tags.get(c.TAG_EXCLUDE, "").lower() == "true",
        est_daily_cost_usd=prices.daily_from_monthly(
            prices.rds_instance_monthly(region, db["DBInstanceClass"], db.get("Engine"))),
        attributes={
            "instance_class": db["DBInstanceClass"],
            "engine": db.get("Engine"),
            "allocated_storage_gib": db.get("AllocatedStorage"),
            "storage_type": db.get("StorageType"),
        },
    )

    if status in INACTIVE_STATUSES:
        return Observation(result=c.CLEAR, active=False, reason=f"status {status}", **common), False
    if status != "available":
        return Observation(result=c.UNKNOWN, reason=f"status {status}", **common), False

    mark = False
    if remediated is not None:
        # The framework stopped this instance and it is available again.
        hours = settings.rds_recheck_hours
        restarted_at = remediated.get("restarted_at")
        if restarted_at is None:
            return (Observation(result=c.UNKNOWN, reason="restarted after a framework stop; "
                                f"restarted_at set, judged after {hours} h", **common), True)
        since = now - parse_iso(restarted_at)
        if since < dt.timedelta(hours=hours):
            return (Observation(result=c.UNKNOWN, reason=f"restarted {iso(parse_iso(restarted_at))}, "
                                f"under the {hours} h re-check window", **common), False)
    else:
        hours = settings.rds_observation_hours
        created = db.get("InstanceCreateTime")
        if created is None or now - created < dt.timedelta(hours=hours):
            return Observation(result=c.UNKNOWN, reason=f"exists for less than the {hours} h window",
                               **common), False

    window = dt.timedelta(hours=hours)
    period = metric_period(hours)
    expected = int(window.total_seconds() // period)
    try:
        max_conn, avg_cpu, points = metrics_fn(db["DBInstanceIdentifier"], now - window, now, period)
    except Exception as exc:  # noqa: BLE001 - any metric failure means UNKNOWN
        return Observation(result=c.UNKNOWN, reason=f"GetMetricData failed: {exc}", **common), mark
    if max_conn is None or avg_cpu is None or points < expected * MIN_COVERAGE:
        return Observation(result=c.UNKNOWN,
                           reason=f"missing metric data ({points} of {expected} periods)", **common), mark

    common["attributes"].update(cpu_average=round(avg_cpu, 3), max_connections=max_conn,
                                judged_over_hours=hours)
    if max_conn == 0 and avg_cpu < settings.cpu_threshold:
        return Observation(result=c.MATCH, active=True,
                           reason=f"0 connections, average CPU {avg_cpu:.2f}% over {hours} h", **common), mark
    return Observation(result=c.CLEAR, active=True,
                       reason=f"max connections {max_conn:g}, average CPU {avg_cpu:.2f}%", **common), mark


def scan_region(region, settings, now, remediated):
    """Runs in a worker thread. Read-only AWS calls; remediated is a read-only dict."""
    dbs = describe_region(region)
    cw = client("cloudwatch", region)

    def metrics_fn(db_id, start, end, period):
        return rds_metrics(cw, db_id, start, end, period)

    return [evaluate(db, region, settings, now, metrics_fn, remediated.get(db["DBInstanceArn"]))
            for db in dbs]


def run(settings, store, log, now=None, regions=None):
    now = now or utc_now()
    # Records the framework stopped, read once in the main thread (the store is
    # not shared with the worker threads).
    remediated = {i["resource_arn"]: i for i in store.query_status(c.REMEDIATED, waste_type=c.WASTE_RDS_IDLE)}
    regions = regions if regions is not None else resolve_regions(settings)
    region_run = for_each_region(regions, lambda r: scan_region(r, settings, now, remediated), log)

    outcomes, results, seen, errors, marked = Counter(), Counter(), set(), 0, 0
    for region in sorted(region_run.results):
        for obs, mark in region_run.results[region]:
            seen.add(obs.resource_arn)
            results[obs.result] += 1
            try:
                if mark and store.mark_restarted(obs.resource_arn, obs.waste_type, now=now):
                    marked += 1
                    log.info("restart_marked", resource_arn=obs.resource_arn,
                             recheck_hours=settings.rds_recheck_hours)
                outcomes[store.record(obs, now=now)] += 1
            except Exception:  # noqa: BLE001 - finish the run, then fail it
                errors += 1
                log.error("state_write_failed", exc_info=True, resource_arn=obs.resource_arn)

    resolved_missing = store.reconcile_missing(c.WASTE_RDS_IDLE, seen, region_run.clean_regions, now=now)

    summary = {
        "scanner": COMPONENT,
        "profile": settings.profile,
        "regions_clean": sorted(region_run.clean_regions),
        "regions_failed": region_run.failed,
        "evaluated": len(seen),
        "results": dict(results),
        "outcomes": dict(outcomes),
        "restarts_marked": marked,
        "resolved_missing": resolved_missing,
        "errors": errors,
    }
    log.info("scan_complete", **summary)
    if errors:
        raise RuntimeError(f"{errors} state write(s) failed; see state_write_failed log lines")
    return summary


def handler(event, context):
    settings = load_settings()
    log = get_logger(COMPONENT).bind(request_id=getattr(context, "aws_request_id", None))
    store = StateStore(settings.state_table_name, log)
    return run(settings, store, log)
