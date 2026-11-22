"""finops-scanner-eip: detects unassociated Elastic IPs (waste type eip-unassociated).

Read-only (Plan 6.0_Final, Phase 2).

* Route 53 is global, so it is read once per run, before the region loop:
  every hosted zone (public and private) and every A record value. An address
  that appears in any A record gets dns_referenced=true, which keeps the
  remediator from releasing it (Phase 3).
* In every scanned region, DescribeAddresses. No AssociationId gives MATCH.
  An associated address gives CLEAR. A released address is no longer listed,
  so reconcile_missing() resolves its record (clean regions only).
* If the Route 53 lookup fails, every address is UNKNOWN for this run (choice):
  a record must never claim dns_referenced=false when DNS was not checked.
* finops-exclude=true is passed on, so the record becomes EXCLUDED.
"""
from collections import Counter

from finops_common import constants as c
from finops_common import prices
from finops_common.log import get_logger
from finops_common.regions import client, for_each_region, resolve_regions
from finops_common.settings import load_settings
from finops_common.state import Observation, StateStore, utc_now

COMPONENT = "scanner-eip"
ROUTE53_REGION = "us-east-1"  # Route 53 is a global service served from us-east-1


def dns_a_records():
    """IP address -> sorted list of A record names that point at it, across all zones."""
    r53 = client("route53", ROUTE53_REGION)
    refs = {}
    for page in r53.get_paginator("list_hosted_zones").paginate():
        for zone in page["HostedZones"]:
            for rpage in r53.get_paginator("list_resource_record_sets").paginate(HostedZoneId=zone["Id"]):
                for rrset in rpage["ResourceRecordSets"]:
                    if rrset["Type"] != "A":
                        continue
                    for rr in rrset.get("ResourceRecords", []):  # alias records have none
                        refs.setdefault(rr["Value"], set()).add(rrset["Name"])
    return {ip: sorted(names) for ip, names in refs.items()}


def describe_addresses(region):
    return client("ec2", region).describe_addresses()["Addresses"]


def evaluate(addr, region, account_id, dns_refs):
    """One Observation for one address. dns_refs is None when Route 53 could not be read."""
    tags = {t["Key"]: t["Value"] for t in addr.get("Tags", [])}
    ident = addr.get("AllocationId") or addr["PublicIp"]  # EC2-Classic addresses have no allocation id
    ip = addr["PublicIp"]
    attributes = {"public_ip": ip}
    common = dict(
        resource_arn=f"arn:aws:ec2:{region}:{account_id}:elastic-ip/{ident}",
        waste_type=c.WASTE_EIP_UNASSOCIATED,
        resource_type=c.RESOURCE_EIP,
        region=region,
        excluded=tags.get(c.TAG_EXCLUDE, "").lower() == "true",
        est_daily_cost_usd=prices.daily_from_monthly(prices.eip_monthly(region)),
        attributes=attributes,
    )
    if dns_refs is None:
        return Observation(result=c.UNKNOWN, reason="Route 53 lookup failed", **common)

    names = dns_refs.get(ip, [])
    attributes["dns_referenced"] = bool(names)
    if names:
        attributes["dns_records"] = names
    if addr.get("AssociationId"):
        return Observation(result=c.CLEAR, active=True,
                           reason=f"associated ({addr['AssociationId']})", **common)
    return Observation(result=c.MATCH, reason="no AssociationId", **common)


def run(settings, store, log, account_id, now=None, regions=None):
    now = now or utc_now()
    try:
        dns_refs = dns_a_records()
    except Exception as exc:  # noqa: BLE001 - any failure means DNS unknown
        dns_refs = None
        log.warning("route53_lookup_failed", error=f"{type(exc).__name__}: {exc}")

    regions = regions if regions is not None else resolve_regions(settings)
    region_run = for_each_region(
        regions,
        lambda r: [evaluate(a, r, account_id, dns_refs) for a in describe_addresses(r)],
        log)

    outcomes, results, seen, errors = Counter(), Counter(), set(), 0
    for region in sorted(region_run.results):
        for obs in region_run.results[region]:
            seen.add(obs.resource_arn)
            results[obs.result] += 1
            try:
                outcomes[store.record(obs, now=now)] += 1
            except Exception:  # noqa: BLE001 - finish the run, then fail it
                errors += 1
                log.error("state_write_failed", exc_info=True, resource_arn=obs.resource_arn)

    resolved_missing = store.reconcile_missing(
        c.WASTE_EIP_UNASSOCIATED, seen, region_run.clean_regions, now=now)

    summary = {
        "scanner": COMPONENT,
        "profile": settings.profile,
        "regions_clean": sorted(region_run.clean_regions),
        "regions_failed": region_run.failed,
        "route53_checked": dns_refs is not None,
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
    # Account ID from the function ARN: DescribeAddresses has no owner field.
    return run(settings, store, log, context.invoked_function_arn.split(":")[4])
