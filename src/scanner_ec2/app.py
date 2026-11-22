"""finops-scanner-ec2: detects idle EC2 instances (waste type ec2-idle).

Read-only (Plan 6.0_Final, Phase 2). For every instance in every scanned region:

* the instance state is read first. Stopped, stopping, shutting-down or
  terminated gives CLEAR (inactive). pending gives UNKNOWN.
* a running instance is judged over Ec2ObservationHours. It must have been
  running for the whole window (LaunchTime is reset by every start, so an
  instance the framework stopped and someone restarted is judged over a fresh
  window). Average CPUUtilization under CpuThreshold gives MATCH, otherwise
  CLEAR. Missing or sparse metric data gives UNKNOWN.
* storage_class comes from RootDeviceType and DescribeInstanceTypes.
* finops-exclude=true is passed on, so the record becomes EXCLUDED.

Records that are DETECTED but whose instance no longer appears in a region that
scanned cleanly are resolved by StateStore.reconcile_missing().
"""
import datetime as dt
from collections import Counter

from finops_common import constants as c
from finops_common import prices
from finops_common.log import get_logger
from finops_common.regions import client, for_each_region, resolve_regions
from finops_common.settings import load_settings
from finops_common.state import Observation, StateStore, iso, utc_now

COMPONENT = "scanner-ec2"

INACTIVE_STATES = frozenset({"stopping", "stopped", "shutting-down", "terminated"})

# A running instance needs datapoints for at least half the expected periods in
# the window, so a few stray datapoints can't make it look idle.
MIN_COVERAGE = 0.5


# ---------------------------------------------------------------- reads ----

def classify_storage(root_device_type, type_info):
    """ebs, local-nvme or instance-store (design document Section 4.2).

    local-nvme means an EBS-backed instance whose type carries instance store
    disks (the d families). Their data is lost on stop, which the remediator
    warns about.
    """
    if root_device_type == "instance-store":
        return c.STORAGE_INSTANCE_STORE
    if (type_info or {}).get("InstanceStorageSupported"):
        return c.STORAGE_LOCAL_NVME
    return c.STORAGE_EBS


def metric_period(window_hours):
    """5-minute periods for short (TEST) windows, hourly for long ones."""
    return 300 if window_hours <= 24 else 3600


def cpu_average(cw, instance_id, start, end, period):
    """Average CPUUtilization over [start, end]. Returns (average, datapoints)."""
    query = {
        "Id": "cpu",
        "MetricStat": {
            "Metric": {
                "Namespace": "AWS/EC2",
                "MetricName": "CPUUtilization",
                "Dimensions": [{"Name": "InstanceId", "Value": instance_id}],
            },
            "Period": period,
            "Stat": "Average",
        },
        "ReturnData": True,
    }
    values, token = [], None
    while True:
        kwargs = {"MetricDataQueries": [query], "StartTime": start, "EndTime": end,
                  "ScanBy": "TimestampAscending"}
        if token:
            kwargs["NextToken"] = token
        resp = cw.get_metric_data(**kwargs)
        for result in resp.get("MetricDataResults", []):
            values.extend(result.get("Values", []))
        token = resp.get("NextToken")
        if not token:
            break
    if not values:
        return None, 0
    return sum(values) / len(values), len(values)


def describe_region(region):
    """Every instance in the region, plus storage facts for each instance type."""
    ec2 = client("ec2", region)
    instances = []
    for page in ec2.get_paginator("describe_instances").paginate():
        for reservation in page["Reservations"]:
            for inst in reservation["Instances"]:
                instances.append({**inst, "_owner": reservation["OwnerId"]})

    types = sorted({i["InstanceType"] for i in instances})
    type_info = {}
    for start in range(0, len(types), 100):
        resp = ec2.describe_instance_types(InstanceTypes=types[start:start + 100])
        for t in resp["InstanceTypes"]:
            type_info[t["InstanceType"]] = t
    return instances, type_info


# ------------------------------------------------------------- decision ----

def evaluate(inst, type_info, region, settings, now, cpu_fn):
    """One Observation for one instance. cpu_fn(instance_id, start, end, period)."""
    instance_id = inst["InstanceId"]
    itype = inst["InstanceType"]
    tags = {t["Key"]: t["Value"] for t in inst.get("Tags", [])}
    state = inst["State"]["Name"]
    monthly = prices.ec2_instance_monthly(region, itype)
    common = dict(
        resource_arn=f"arn:aws:ec2:{region}:{inst['_owner']}:instance/{instance_id}",
        waste_type=c.WASTE_EC2_IDLE,
        resource_type=c.RESOURCE_EC2_INSTANCE,
        region=region,
        excluded=tags.get(c.TAG_EXCLUDE, "").lower() == "true",
        est_daily_cost_usd=prices.daily_from_monthly(monthly),
        attributes={
            "storage_class": classify_storage(inst.get("RootDeviceType"), type_info.get(itype)),
            "instance_type": itype,
        },
    )

    if state in INACTIVE_STATES:
        return Observation(result=c.CLEAR, active=False, reason=f"instance {state}", **common)
    if state != "running":
        return Observation(result=c.UNKNOWN, reason=f"instance {state}", **common)

    window = dt.timedelta(hours=settings.ec2_observation_hours)
    launched = inst["LaunchTime"]
    if now - launched < window:
        return Observation(result=c.UNKNOWN,
                           reason=f"running since {iso(launched)}, under the {settings.ec2_observation_hours} h window",
                           **common)

    period = metric_period(settings.ec2_observation_hours)
    expected = int(window.total_seconds() // period)
    try:
        avg, points = cpu_fn(instance_id, now - window, now, period)
    except Exception as exc:  # noqa: BLE001 - any metric failure means UNKNOWN
        return Observation(result=c.UNKNOWN, reason=f"GetMetricData failed: {exc}", **common)
    if points == 0 or points < expected * MIN_COVERAGE:
        return Observation(result=c.UNKNOWN,
                           reason=f"missing metric data ({points} of {expected} periods)", **common)

    common["attributes"]["cpu_average"] = round(avg, 3)
    if avg < settings.cpu_threshold:
        return Observation(result=c.MATCH, reason=f"average CPU {avg:.2f}% < {settings.cpu_threshold}%", **common)
    return Observation(result=c.CLEAR, active=True,
                       reason=f"average CPU {avg:.2f}% >= {settings.cpu_threshold}%", **common)


def scan_region(region, settings, now):
    """Runs in a worker thread. Read-only AWS calls only; no state writes."""
    instances, type_info = describe_region(region)
    cw = client("cloudwatch", region)

    def cpu_fn(instance_id, start, end, period):
        return cpu_average(cw, instance_id, start, end, period)

    return [evaluate(i, type_info, region, settings, now, cpu_fn) for i in instances]


# ------------------------------------------------------------------ run ----

def run(settings, store, log, now=None, regions=None):
    now = now or utc_now()
    regions = regions if regions is not None else resolve_regions(settings)
    region_run = for_each_region(regions, lambda r: scan_region(r, settings, now), log)

    outcomes = Counter()
    results = Counter()
    seen = set()
    errors = 0
    for region in sorted(region_run.results):
        for obs in region_run.results[region]:
            seen.add(obs.resource_arn)
            results[obs.result] += 1
            try:
                outcomes[store.record(obs, now=now)] += 1
            except Exception:  # noqa: BLE001 - finish the run, then fail it
                errors += 1
                log.error("state_write_failed", exc_info=True, resource_arn=obs.resource_arn)

    resolved_missing = store.reconcile_missing(c.WASTE_EC2_IDLE, seen, region_run.clean_regions, now=now)

    summary = {
        "scanner": COMPONENT,
        "profile": settings.profile,
        "regions_clean": sorted(region_run.clean_regions),
        "regions_failed": region_run.failed,
        "evaluated": len(seen),
        "results": dict(results),
        "outcomes": dict(outcomes),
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
