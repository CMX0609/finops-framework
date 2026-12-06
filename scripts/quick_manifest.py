#!/usr/bin/env python3
"""Amazon Quick manifests for Step 5.7: the non-empty findings/ and anomalies/ files.

Run from the repository root (PowerShell, venv, AWS_PROFILE=finops, after `aws sso login`):

  python scripts/quick_manifest.py

Reads the reports bucket name from the finops-foundation stack outputs, lists
findings/ and anomalies/, and writes one Quick Sight manifest per prefix to
docs/evidence/phase5/quick/ (findings-manifest.json, anomalies-manifest.json).
Each manifest lists the objects one by one as s3:// URIs, with format JSON.

Empty objects are left out. The remediator writes a findings file on every
run, also when the run found nothing (248 of 306 files were empty on
2026-12-06), and Quick's documentation does not say how it treats an empty
file. Read-only: nothing in AWS changes. In Quick, the files are uploaded with
"Upload a JSON manifest file" (Plan 6.0_Final, Amazon Quick row; design
document Section 15).
"""
import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
OUT = REPO / "docs" / "evidence" / "phase5" / "quick"
HOME_REGION = "ap-southeast-1"
FOUNDATION = "finops-foundation"
PREFIXES = {"findings": "findings/", "anomalies": "anomalies/"}


def non_empty_keys(s3, bucket, prefix):
    """Sorted keys of the non-empty objects under prefix, and how many empty ones were left out."""
    kept, empty = [], 0
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        for obj in page.get("Contents", []):
            if obj["Size"] > 0:
                kept.append(obj["Key"])
            else:
                empty += 1
    return sorted(kept), empty


def manifest(bucket, keys):
    """Quick Sight manifest format: explicit URIs, JSON files."""
    return {"fileLocations": [{"URIs": [f"s3://{bucket}/{k}" for k in keys]}],
            "globalUploadSettings": {"format": "JSON"}}


def reports_bucket(cfn):
    resp = cfn.describe_stacks(StackName=FOUNDATION)
    outputs = {o["OutputKey"]: o["OutputValue"] for o in resp["Stacks"][0].get("Outputs", [])}
    return outputs["ReportsBucketName"]


def write_manifests(s3, bucket, out_dir, out=print):
    """Write one manifest per prefix that has non-empty objects. Returns {name: (listed, empty)}."""
    out_dir.mkdir(parents=True, exist_ok=True)
    counts = {}
    for name, prefix in PREFIXES.items():
        keys, empty = non_empty_keys(s3, bucket, prefix)
        counts[name] = (len(keys), empty)
        if not keys:
            out(f"{name}: no non-empty objects under s3://{bucket}/{prefix}; no manifest written")
            continue
        path = out_dir / f"{name}-manifest.json"
        path.write_text(json.dumps(manifest(bucket, keys), indent=2) + "\n", encoding="utf-8")
        shown = path.relative_to(REPO) if path.is_relative_to(REPO) else path
        out(f"{name}: {len(keys)} files listed, {empty} empty left out -> {shown}")
    return counts


def main(argv=None):
    argparse.ArgumentParser(description=__doc__.splitlines()[0]).parse_args(argv)
    import boto3
    session = boto3.session.Session()
    bucket = reports_bucket(session.client("cloudformation", region_name=HOME_REGION))
    write_manifests(session.client("s3", region_name=HOME_REGION), bucket, OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
