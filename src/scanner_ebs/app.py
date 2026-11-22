"""finops-scanner-ebs: detects unattached EBS volumes (waste type ebs-unattached).

Read-only (Plan 6.0_Final, Phase 2). In every scanned region:

* DescribeVolumes filtered to status=available. Each available volume is a
  MATCH. The grace period (EbsGraceDays) is the remediator's job, so detection
  is immediate.
* Attached and deleted volumes are not returned by the filtered call. Their
  DETECTED records are resolved by StateStore.reconcile_missing() for regions
  that scanned cleanly (CLEAR: attached or deleted).
* In the home region only, the AWS Config rule ec2-volume-inuse-check is read
  and its result stored on the record as evidence (config_inuse_check). The
  evidence never changes the scanner's result, and a failed Config call only
  leaves the attribute out.
* finops-exclude=true is passed on, so the record becomes EXCLUDED.
"""
import os
from collections import Counter

from botocore.exceptions import ClientError

from finops_common import constants as c
from finops_common import prices
from finops_common.log import get_logger
from finops_common.regions import client, for_each_region, resolve_regions
from finops_common.settings import load_settings
from finops_common.state import Observation, StateStore, iso, utc_now

COMPONENT = "scanner-ebs"
DEFAULT_CONFIG_RULE = "ec2-volume-inuse-check"


def describe_available(region):
    """Every volume with status available in the region."""
    ec2 = client("ec2", region)
    volumes = []
    for page in ec2.get_paginator("describe_volumes").paginate(
            Filters=[{"Name": "status", "Values": ["available"]}]):
        volumes.extend(page["Volumes"])
    return volumes


def config_evidence(region, rule_name, log):
    """volume id -> COMPLIANT / NON_COMPLIANT from the Config rule, or {} if unavailable."""
    cfg = client("config", region)
    results = {}
    token = None
    try:
        while True:
            kwargs = {"ConfigRuleName": rule_name, "Limit": 100}
            if token:
                kwargs["NextToken"] = token
            resp = cfg.get_compliance_details_by_config_rule(**kwargs)
            for r in resp.get("EvaluationResults", []):
                ident = r["EvaluationResultIdentifier"]["EvaluationResultQualifier"]
                if ident.get("ResourceType") == "AWS::EC2::Volume":
                    results[ident["ResourceId"]] = r["ComplianceType"]
            token = resp.get("NextToken")
            if not token:
                return results
    except ClientError as err:
        # NoSuchConfigRuleException in a deployment without Config (the us-east-1
        # clean-deploy test), or a throttle: evidence is optional.
        log.warning("config_evidence_unavailable", region=region, rule=rule_name,
                    error=err.response.get("Error", {}).get("Code"))
        return {}


def evaluate(vol, region, account_id, evidence):
    """One Observation for one available volume."""
    tags = {t["Key"]: t["Value"] for t in vol.get("Tags", [])}
    vol_id = vol["VolumeId"]
    vtype = vol.get("VolumeType")
    size = vol.get("Size")
    attributes = {"volume_type": vtype, "size_gib": size}
    if vol.get("CreateTime"):
        attributes["volume_created"] = iso(vol["CreateTime"])
    if vol_id in evidence:
        attributes["config_inuse_check"] = evidence[vol_id]
    return Observation(
        resource_arn=f"arn:aws:ec2:{region}:{account_id}:volume/{vol_id}",
        waste_type=c.WASTE_EBS_UNATTACHED,
        resource_type=c.RESOURCE_EBS_VOLUME,
        region=region,
        result=c.MATCH,
        excluded=tags.get(c.TAG_EXCLUDE, "").lower() == "true",
        est_daily_cost_usd=prices.daily_from_monthly(prices.ebs_volume_monthly(region, vtype, size)),
        attributes=attributes,
        reason="status available (not attached)",
    )


def scan_region(region, settings, account_id, rule_name, log):
    """Runs in a worker thread. Read-only AWS calls only."""
    volumes = describe_available(region)
    evidence = {}
    if region == settings.home_region and volumes:
        evidence = config_evidence(region, rule_name, log)
    return [evaluate(v, region, account_id, evidence) for v in volumes]


def run(settings, store, log, account_id, now=None, regions=None, rule_name=None):
    now = now or utc_now()
    rule_name = rule_name or os.environ.get("CONFIG_VOLUME_RULE", DEFAULT_CONFIG_RULE)
    regions = regions if regions is not None else resolve_regions(settings)
    region_run = for_each_region(
        regions, lambda r: scan_region(r, settings, account_id, rule_name, log), log)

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
        c.WASTE_EBS_UNATTACHED, seen, region_run.clean_regions, now=now)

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


def account_from_context(context):
    """Account ID from the function ARN (arn:aws:lambda:region:ACCOUNT:function:name).

    DescribeVolumes doesn't return the owner, and this avoids an STS call
    (and an extra permission).
    """
    return context.invoked_function_arn.split(":")[4]


def handler(event, context):
    settings = load_settings()
    log = get_logger(COMPONENT).bind(request_id=getattr(context, "aws_request_id", None))
    store = StateStore(settings.state_table_name, log)
    return run(settings, store, log, account_from_context(context))
