"""finops-scanner-tags: finds resources missing the CostCenter tag (waste type untagged, R8).

Read-only (Plan 6.0_Final, Phase 2). In every scanned region it lists EC2
instances, EBS volumes, Elastic IPs and RDS instances with each service's own
Describe call, so a resource that never had any tag is still found (a tag API
only lists resources that have been tagged at least once).

* CostCenter absent, or present with a blank value (choice), gives MATCH.
  CostCenter present gives CLEAR. Root volumes are checked like any volume,
  so S1r (tags propagated from S1) is scored on its own.
* Terminated or shutting-down instances and deleting databases are skipped,
  so reconcile_missing() resolves their DETECTED records (clean regions only).
* All four Describe calls must succeed for a region to count as clean, so a
  partial listing can never resolve anything.
* Tagging removes no spend, so est_daily_cost_usd is 0 (no saving, R13). The
  resource's own cost is kept as untagged_daily_cost_usd: spend with no owner.
* finops-exclude=true is passed on, so the record becomes EXCLUDED.
"""
import os
from collections import Counter

from finops_common import constants as c
from finops_common import prices
from finops_common.log import get_logger
from finops_common.regions import client, for_each_region, resolve_regions
from finops_common.settings import load_settings
from finops_common.state import Observation, StateStore, utc_now

COMPONENT = "scanner-tags"
SKIP_INSTANCE_STATES = frozenset({"terminated", "shutting-down"})
SKIP_DB_STATUSES = frozenset({"deleting"})


def _tags(pairs):
    return {t["Key"]: t["Value"] for t in pairs or []}


def describe_region(region):
    """[(resource_type, arn_or_id, tags, monthly_cost)] for the four resource types."""
    ec2 = client("ec2", region)
    rds = client("rds", region)
    found = []

    for page in ec2.get_paginator("describe_instances").paginate():
        for res in page["Reservations"]:
            for i in res["Instances"]:
                if i["State"]["Name"] in SKIP_INSTANCE_STATES:
                    continue
                found.append((c.RESOURCE_EC2_INSTANCE, f"instance/{i['InstanceId']}", _tags(i.get("Tags")),
                              prices.ec2_instance_monthly(region, i["InstanceType"])))

    for page in ec2.get_paginator("describe_volumes").paginate():
        for v in page["Volumes"]:
            found.append((c.RESOURCE_EBS_VOLUME, f"volume/{v['VolumeId']}", _tags(v.get("Tags")),
                          prices.ebs_volume_monthly(region, v.get("VolumeType"), v.get("Size"))))

    for a in ec2.describe_addresses()["Addresses"]:
        ident = a.get("AllocationId") or a["PublicIp"]
        found.append((c.RESOURCE_EIP, f"elastic-ip/{ident}", _tags(a.get("Tags")), prices.eip_monthly(region)))

    for page in rds.get_paginator("describe_db_instances").paginate():
        for d in page["DBInstances"]:
            if d["DBInstanceStatus"] in SKIP_DB_STATUSES:
                continue
            inst = prices.rds_instance_monthly(region, d["DBInstanceClass"], d.get("Engine"))
            storage = prices.rds_storage_monthly(region, d.get("StorageType"), d.get("AllocatedStorage"))
            monthly = None if inst is None or storage is None else inst + storage
            found.append((c.RESOURCE_RDS_INSTANCE, d["DBInstanceArn"], _tags(d.get("TagList")), monthly))
    return found


def evaluate(resource_type, ident, tags, monthly, region, account_id, tag_key):
    arn = ident if ident.startswith("arn:") else f"arn:aws:ec2:{region}:{account_id}:{ident}"
    value = (tags.get(tag_key) or "").strip()
    attributes = {"required_tag": tag_key}
    daily = prices.daily_from_monthly(monthly)
    if daily is not None:
        attributes["untagged_daily_cost_usd"] = daily
    common = dict(resource_arn=arn, waste_type=c.WASTE_UNTAGGED, resource_type=resource_type,
                  region=region, excluded=tags.get(c.TAG_EXCLUDE, "").lower() == "true",
                  est_daily_cost_usd=0.0, attributes=attributes)
    if value:
        return Observation(result=c.CLEAR, active=True, reason=f"{tag_key}={value}", **common)
    reason = f"{tag_key} blank" if tag_key in tags else f"{tag_key} missing"
    return Observation(result=c.MATCH, reason=reason, **common)


def run(settings, store, log, account_id, now=None, regions=None, tag_key=None):
    now = now or utc_now()
    tag_key = tag_key or os.environ.get("REQUIRED_TAG_KEY", c.TAG_COST_CENTER)
    regions = regions if regions is not None else resolve_regions(settings)
    region_run = for_each_region(
        regions,
        lambda r: [evaluate(*f, r, account_id, tag_key) for f in describe_region(r)],
        log)

    outcomes, results, seen, errors = Counter(), Counter(), set(), 0
    by_type = Counter()
    for region in sorted(region_run.results):
        for obs in region_run.results[region]:
            seen.add(obs.resource_arn)
            results[obs.result] += 1
            if obs.result == c.MATCH:
                by_type[obs.resource_type] += 1
            try:
                outcomes[store.record(obs, now=now)] += 1
            except Exception:  # noqa: BLE001 - finish the run, then fail it
                errors += 1
                log.error("state_write_failed", exc_info=True, resource_arn=obs.resource_arn)

    resolved_missing = store.reconcile_missing(c.WASTE_UNTAGGED, seen, region_run.clean_regions, now=now)

    summary = {
        "scanner": COMPONENT,
        "profile": settings.profile,
        "required_tag": tag_key,
        "regions_clean": sorted(region_run.clean_regions),
        "regions_failed": region_run.failed,
        "evaluated": len(seen),
        "results": dict(results),
        "untagged_by_type": dict(by_type),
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
    # Account ID from the function ARN: volumes and addresses have no owner field.
    return run(settings, store, log, context.invoked_function_arn.split(":")[4])
