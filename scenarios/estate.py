#!/usr/bin/env python3
"""Scenario estate file for the R13 recovery rate (design document 14.5 and 14.6).

Run once right after a scenario session's stacks are deployed, before the
framework acts on them (deploy-scenarios.sh does this). It reads what the
finops-scenarios stacks actually deployed in each region, prices every
resource from the static price table in finops-common (the same table the
scanners and the remediator use, so both terms of the recovery rate match),
and writes costs/estate/estate-<UTC time>.json to the reports bucket.
finops-reporter divides the savings of actions completed since created_at by
total_monthly_usd.

Priced: EC2 instance hours, every EBS volume including root volumes, Elastic
IPs (public IPv4), RDS instance hours and storage. Not priced, listed in
not_priced with the reason: the S3n hosted zone (not in the price table, not a
waste target, free when deleted within 12 hours), the record, the security
group and the volume attachment (no charge). A resource the table cannot
price stops the script: a guessed denominator would make the rate meaningless.

Usage (repo root, AWS_PROFILE=finops):
    python scenarios/estate.py                 # write to the reports bucket
    python scenarios/estate.py --dry-run       # print only
"""
import argparse
import datetime as dt
import json
import sys
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

# Importing finops_common straight from layers/common must not leave a
# __pycache__ there: sam deploy zips that folder as is, so the cache would
# publish a new layer version with no source change (open issue 27).
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "layers" / "common" / "python"))
from finops_common import prices  # noqa: E402

SCHEMA_VERSION = 1
STACK_NAME = "finops-scenarios"
REGIONS = ("ap-southeast-1", "us-east-1")
HOME_REGION = "ap-southeast-1"
FOUNDATION_STACK = "finops-foundation"
ESTATE_PREFIX = "costs/estate/"
NOT_PRICED = {
    "AWS::Route53::HostedZone": "hosted zone: not in the price table, not a waste target, free when deleted within 12 hours",
    "AWS::Route53::RecordSet": "no charge",
    "AWS::EC2::SecurityGroup": "no charge",
    "AWS::EC2::VolumeAttachment": "no charge (the volume is priced)",
}


class EstateError(Exception):
    """A resource that cannot be priced or found: no file is written."""


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def tag(tags, key):
    return next((t["Value"] for t in tags or [] if t["Key"] == key), None)


def stack_resources(cfn, stack_name):
    """(logical id, type, physical id) of every resource, or None if the stack doesn't exist."""
    try:
        resp = cfn.describe_stack_resources(StackName=stack_name)
    except ClientError as err:
        if "does not exist" in str(err):
            return None
        raise
    return [(r["LogicalResourceId"], r["ResourceType"], r.get("PhysicalResourceId"))
            for r in resp["StackResources"]]


def need(value, what):
    if value is None:
        raise EstateError(f"no price in the static price table for {what}")
    return value


def price_volume(region, vol, scenario, label):
    monthly = need(prices.ebs_volume_monthly(region, vol["VolumeType"], vol["Size"]),
                   f"EBS {vol['VolumeType']} in {region}")
    return {"scenario": label, "kind": "ebs-volume", "region": region, "id": vol["VolumeId"],
            "detail": f"{vol['Size']} GiB {vol['VolumeType']}", "monthly_usd": round(monthly, 4),
            "finops_scenario_tag": scenario}


def collect(region, resources, ec2, rds):
    """Priced and unpriced entries for one region's stack resources."""
    priced, not_priced = [], []
    for logical, rtype, physical in resources:
        if rtype == "AWS::EC2::Instance":
            [res] = ec2.describe_instances(InstanceIds=[physical])["Reservations"]
            inst = res["Instances"][0]
            scenario = tag(inst.get("Tags"), "finops-scenario") or logical
            itype = inst["InstanceType"]
            priced.append({"scenario": scenario, "kind": "ec2-instance", "region": region,
                           "id": physical, "detail": itype,
                           "monthly_usd": round(need(prices.ec2_instance_monthly(region, itype),
                                                     f"EC2 {itype} in {region}"), 4),
                           "finops_scenario_tag": scenario})
            root_name = inst.get("RootDeviceName")
            for bdm in inst.get("BlockDeviceMappings", []):
                if bdm.get("DeviceName") == root_name and "Ebs" in bdm:
                    [vol] = ec2.describe_volumes(VolumeIds=[bdm["Ebs"]["VolumeId"]])["Volumes"]
                    label = "S1r" if scenario == "S1" else f"{scenario} root"
                    priced.append(price_volume(region, vol, scenario, label))
        elif rtype == "AWS::EC2::Volume":
            [vol] = ec2.describe_volumes(VolumeIds=[physical])["Volumes"]
            scenario = tag(vol.get("Tags"), "finops-scenario") or logical
            priced.append(price_volume(region, vol, scenario, scenario))
        elif rtype == "AWS::EC2::EIP":
            key = "AllocationIds" if physical.startswith("eipalloc-") else "PublicIps"
            [addr] = ec2.describe_addresses(**{key: [physical]})["Addresses"]
            scenario = tag(addr.get("Tags"), "finops-scenario") or logical
            priced.append({"scenario": scenario, "kind": "elastic-ip", "region": region,
                           "id": addr.get("AllocationId") or physical, "detail": addr.get("PublicIp"),
                           "monthly_usd": round(need(prices.eip_monthly(region), f"public IPv4 in {region}"), 4),
                           "finops_scenario_tag": scenario})
        elif rtype == "AWS::RDS::DBInstance":
            [db] = rds.describe_db_instances(DBInstanceIdentifier=physical)["DBInstances"]
            scenario = tag(db.get("TagList"), "finops-scenario") or logical
            inst = need(prices.rds_instance_monthly(region, db["DBInstanceClass"], db["Engine"]),
                        f"RDS {db['DBInstanceClass']} {db['Engine']} in {region}")
            store = need(prices.rds_storage_monthly(region, db["StorageType"], db["AllocatedStorage"]),
                         f"RDS {db['StorageType']} storage in {region}")
            priced.append({"scenario": scenario, "kind": "rds-instance", "region": region, "id": physical,
                           "detail": f"{db['DBInstanceClass']} {db['Engine']}", "monthly_usd": round(inst, 4),
                           "finops_scenario_tag": scenario})
            priced.append({"scenario": f"{scenario} storage", "kind": "rds-storage", "region": region,
                           "id": physical, "detail": f"{db['AllocatedStorage']} GiB {db['StorageType']}",
                           "monthly_usd": round(store, 4), "finops_scenario_tag": scenario})
        elif rtype in NOT_PRICED:
            not_priced.append({"logical_id": logical, "type": rtype, "region": region, "id": physical,
                               "reason": NOT_PRICED[rtype]})
        else:
            raise EstateError(f"{logical} ({rtype}) in {region} has no pricing rule")
    return priced, not_priced


def build(now, regions_found, priced, not_priced):
    return {
        "schema_version": SCHEMA_VERSION,
        "created_at": iso(now),
        "price_table_date": prices.PRICE_DATE,
        "stack_name": STACK_NAME,
        "regions": regions_found,
        "resources": priced,
        "not_priced": not_priced,
        "total_monthly_usd": round(sum(r["monthly_usd"] for r in priced), 4),
        "note": "Whole scenario estate before the framework acted (Plan 6.0_Final R13 definition). "
                "A scenario estate built mostly from waste gives a far higher recovery rate than a real account.",
    }


def estate_key(now):
    return f"{ESTATE_PREFIX}estate-{now:%Y%m%dT%H%M%SZ}.json"


def reports_bucket(cfn):
    outs = cfn.describe_stacks(StackName=FOUNDATION_STACK)["Stacks"][0].get("Outputs", [])
    return next(o["OutputValue"] for o in outs if o["OutputKey"] == "ReportsBucketName")


def run(session, now, dry_run, out=print):
    priced, not_priced, found = [], [], []
    for region in REGIONS:
        resources = stack_resources(session.client("cloudformation", region_name=region), STACK_NAME)
        if resources is None:
            out(f"{region}: no {STACK_NAME} stack, nothing to price")
            continue
        found.append(region)
        p, n = collect(region, resources, session.client("ec2", region_name=region),
                       session.client("rds", region_name=region))
        priced += p
        not_priced += n
    if not priced:
        raise EstateError(f"no {STACK_NAME} resources found in {', '.join(REGIONS)}")
    estate = build(now, found, priced, not_priced)
    for r in priced:
        out(f"  {r['scenario']:<12} {r['kind']:<13} {r['region']:<15} {r['id']:<24} {r['detail']:<22} "
            f"USD {r['monthly_usd']:>8.4f}/month")
    for n in not_priced:
        out(f"  (not priced) {n['logical_id']} {n['type']} in {n['region']}: {n['reason']}")
    out(f"Total: USD {estate['total_monthly_usd']:.4f} per month, created_at {estate['created_at']}, "
        f"price table {prices.PRICE_DATE}")
    key = estate_key(now)
    if dry_run:
        out(f"--dry-run: not written (would be {key})")
        return estate, None
    bucket = reports_bucket(session.client("cloudformation", region_name=HOME_REGION))
    session.client("s3", region_name=HOME_REGION).put_object(
        Bucket=bucket, Key=key, ContentType="application/json",
        Body=(json.dumps(estate, indent=1, sort_keys=True) + "\n").encode())
    out(f"Written: s3://{bucket}/{key}")
    return estate, key


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dry-run", action="store_true", help="print the estate, write nothing")
    args = ap.parse_args(argv)
    try:
        run(boto3.session.Session(), dt.datetime.now(dt.timezone.utc).replace(microsecond=0), args.dry_run)
    except EstateError as err:
        print(f"ERROR: {err}. No estate file written.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
