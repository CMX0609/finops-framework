#!/usr/bin/env python3
"""
One-off price snapshot for the static price table (Plan 6.0_Final, global
conventions: "Static price table in finops-common for ap-southeast-1 and
us-east-1, with its date recorded").

Reads public on-demand prices from the AWS Price List API (GetProducts,
endpoint us-east-1). Read-only and free. The framework itself never calls the
Pricing API at run time: the values printed here are copied once into the
design document and, in Phase 2, into finops-common.

Usage (repo root, AWS_PROFILE=finops):
    python scripts/price_snapshot.py

Writes docs/evidence/price-snapshot-<YYYYMMDD>.json and prints a summary.
Items with no match print NO MATCH so the filter can be fixed, never guessed.
"""
import datetime as dt
import json
import sys
from pathlib import Path

import boto3
from botocore.config import Config

REGIONS = ["ap-southeast-1", "us-east-1"]
EC2_TYPES = ["t3.micro", "t3.small", "t3.medium", "t3.large", "m5.large", "c5d.large"]
RDS_TYPES = ["db.t4g.micro", "db.t3.micro"]
RDS_ENGINES = ["PostgreSQL", "MySQL"]
EBS_TYPES = ["gp3", "gp2", "io1", "st1", "sc1", "standard"]

pricing = boto3.client("pricing", config=Config(region_name="us-east-1",
                                                retries={"max_attempts": 10, "mode": "standard"}))


def products(service, **attrs):
    flt = [{"Type": "TERM_MATCH", "Field": k, "Value": v} for k, v in attrs.items()]
    out, token = [], None
    while True:
        kw = {"ServiceCode": service, "Filters": flt, "FormatVersion": "aws_v1", "MaxResults": 100}
        if token:
            kw["NextToken"] = token
        resp = pricing.get_products(**kw)
        out += [json.loads(p) for p in resp["PriceList"]]
        token = resp.get("NextToken")
        if not token:
            return out


def ondemand(product):
    """Return (price_usd, unit, description, effective_date) for the OnDemand term."""
    terms = product.get("terms", {}).get("OnDemand", {})
    for term in terms.values():
        for dim in term["priceDimensions"].values():
            return (float(dim["pricePerUnit"].get("USD", "nan")), dim["unit"],
                    dim.get("description", ""), term.get("effectiveDate", ""))
    return None


def record(rows, item, region, matches, pick=lambda a: True):
    found = [p for p in matches if pick(p["product"]["attributes"])]
    prices = {ondemand(p) for p in found if ondemand(p)}
    nonzero = sorted({x for x in prices if x[0] > 0}) or sorted(prices)
    if not nonzero:
        rows.append({"item": item, "region": region, "status": "NO MATCH"})
        return
    price, unit, desc, eff = nonzero[0]
    rows.append({"item": item, "region": region, "status": "OK" if len(nonzero) == 1 else f"{len(nonzero)} prices, lowest kept",
                 "usd": price, "unit": unit, "description": desc, "effective_date": eff,
                 "usagetype": found[0]["product"]["attributes"].get("usagetype", "")})


def main():
    rows = []
    for r in REGIONS:
        for t in EC2_TYPES:
            m = products("AmazonEC2", regionCode=r, instanceType=t, operatingSystem="Linux",
                         tenancy="Shared", preInstalledSw="NA", capacitystatus="Used",
                         licenseModel="No License required")
            record(rows, f"EC2 {t} Linux on-demand", r, m)
        for v in EBS_TYPES:
            m = products("AmazonEC2", regionCode=r, productFamily="Storage", volumeApiName=v)
            record(rows, f"EBS {v} storage", r, m)
        m = products("AmazonEC2", regionCode=r, productFamily="Storage Snapshot")
        record(rows, "EBS snapshot (standard tier)", r, m,
               lambda a: a.get("usagetype", "").endswith("EBS:SnapshotUsage"))
        m = products("AmazonVPC", regionCode=r)
        record(rows, "Public IPv4 address, idle", r, m,
               lambda a: a.get("usagetype", "").endswith("PublicIPv4:IdleAddress"))
        record(rows, "Public IPv4 address, in use", r, m,
               lambda a: a.get("usagetype", "").endswith("PublicIPv4:InUseAddress"))
        for t in RDS_TYPES:
            for e in RDS_ENGINES:
                m = products("AmazonRDS", regionCode=r, instanceType=t, databaseEngine=e,
                             deploymentOption="Single-AZ")
                record(rows, f"RDS {t} {e} Single-AZ", r, m)
        m = products("AmazonRDS", regionCode=r, productFamily="Database Storage",
                     deploymentOption="Single-AZ")
        record(rows, "RDS gp2 storage Single-AZ", r, m,
               lambda a: a.get("volumeType") == "General Purpose")
        record(rows, "RDS gp3 storage Single-AZ", r, m,
               lambda a: a.get("volumeType") == "General Purpose-GP3")
        m = products("AmazonRDS", regionCode=r, productFamily="Storage Snapshot")
        record(rows, "RDS backup/snapshot storage", r, m,
               lambda a: "ChargedBackupUsage" in a.get("usagetype", ""))

    today = dt.date.today()
    out = Path("docs/evidence") / f"price-snapshot-{today:%Y%m%d}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"retrieved": today.isoformat(),
                               "source": "AWS Price List API GetProducts (us-east-1 endpoint), OnDemand terms",
                               "rows": rows}, indent=2), encoding="utf-8")

    for x in rows:
        if x["status"] == "NO MATCH":
            print(f"NO MATCH  {x['region']:15} {x['item']}")
        else:
            print(f"{x['status'][:18]:18} {x['region']:15} {x['item']:36} {x['usd']:.6f} USD / {x['unit']}")
    misses = sum(x["status"] == "NO MATCH" for x in rows)
    print(f"\n{len(rows)} items, {misses} with no match. Saved {out}")
    return 1 if misses else 0


if __name__ == "__main__":
    sys.exit(main())
