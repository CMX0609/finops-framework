"""Amazon Quick manifest helper, Step 5.7 (scripts/quick_manifest.py; pytest + moto)."""
import importlib.util
import json

import boto3
from moto import mock_aws

from conftest import HOME_REGION, REPO

_spec = importlib.util.spec_from_file_location("quick_manifest", REPO / "scripts" / "quick_manifest.py")
qm = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(qm)

BUCKET = "finops-reports-111122223333-ap-southeast-1"


def _bucket(objects):
    s3 = boto3.client("s3", region_name=HOME_REGION)
    s3.create_bucket(Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": HOME_REGION})
    for key, body in objects.items():
        s3.put_object(Bucket=BUCKET, Key=key, Body=body)
    return s3


LINE = b'{"action": "alert-only", "waste_type": "ec2-idle"}\n'


@mock_aws
def test_empty_findings_files_are_left_out_and_keys_sorted():
    s3 = _bucket({
        "findings/year=2026/month=12/day=06/run-20261206T081549Z-b.jsonl": b"",
        "findings/year=2026/month=12/day=06/run-20261206T071549Z-a.jsonl": LINE,
        "findings/year=2026/month=11/day=25/decision-20261125T114929Z-c.jsonl": LINE + LINE,
        "costs/estate/estate-1.json": b"{}",
    })
    keys, empty = qm.non_empty_keys(s3, BUCKET, "findings/")
    assert keys == ["findings/year=2026/month=11/day=25/decision-20261125T114929Z-c.jsonl",
                    "findings/year=2026/month=12/day=06/run-20261206T071549Z-a.jsonl"]
    assert empty == 1


@mock_aws
def test_paginates_past_one_page():
    s3 = _bucket({f"findings/f-{i:04d}.jsonl": (LINE if i % 2 else b"") for i in range(1003)})
    keys, empty = qm.non_empty_keys(s3, BUCKET, "findings/")
    assert (len(keys), empty) == (501, 502)


def test_manifest_uses_quick_format_with_s3_uris():
    m = qm.manifest(BUCKET, ["findings/a.jsonl", "findings/b.jsonl"])
    assert m == {"fileLocations": [{"URIs": [f"s3://{BUCKET}/findings/a.jsonl",
                                             f"s3://{BUCKET}/findings/b.jsonl"]}],
                 "globalUploadSettings": {"format": "JSON"}}


class FakeCfn:
    def __init__(self):
        self.asked = []

    def describe_stacks(self, StackName):
        self.asked.append(StackName)
        return {"Stacks": [{"Outputs": [{"OutputKey": "AuditBucketName", "OutputValue": "audit"},
                                        {"OutputKey": "ReportsBucketName", "OutputValue": BUCKET}]}]}


def test_bucket_name_comes_from_the_foundation_outputs():
    cfn = FakeCfn()
    assert qm.reports_bucket(cfn) == BUCKET
    assert cfn.asked == ["finops-foundation"]


@mock_aws
def test_write_manifests_writes_both_files(tmp_path):
    s3 = _bucket({
        "findings/x/run-1.jsonl": LINE,
        "findings/x/run-2.jsonl": b"",
        "anomalies/year=2026/month=11/day=27/anomaly-1.json": b'{"record_type": "anomaly"}\n',
    })
    lines = []
    counts = qm.write_manifests(s3, BUCKET, tmp_path, out=lines.append)
    assert counts == {"findings": (1, 1), "anomalies": (1, 0)}
    findings = json.loads((tmp_path / "findings-manifest.json").read_text(encoding="utf-8"))
    anomalies = json.loads((tmp_path / "anomalies-manifest.json").read_text(encoding="utf-8"))
    assert findings["fileLocations"][0]["URIs"] == [f"s3://{BUCKET}/findings/x/run-1.jsonl"]
    assert anomalies["fileLocations"][0]["URIs"] == [
        f"s3://{BUCKET}/anomalies/year=2026/month=11/day=27/anomaly-1.json"]
    assert lines[0].startswith("findings: 1 files listed, 1 empty left out")


@mock_aws
def test_no_manifest_when_a_prefix_has_nothing(tmp_path):
    s3 = _bucket({"findings/x/run-2.jsonl": b""})
    lines = []
    counts = qm.write_manifests(s3, BUCKET, tmp_path, out=lines.append)
    assert counts == {"findings": (0, 1), "anomalies": (0, 0)}
    assert not list(tmp_path.iterdir())
    assert "no manifest written" in lines[0] and "no manifest written" in lines[1]


def test_manifest_file_has_no_byte_order_mark(tmp_path):
    with mock_aws():
        s3 = _bucket({"findings/x/run-1.jsonl": LINE})
        qm.write_manifests(s3, BUCKET, tmp_path, out=lambda _l: None)
    assert not (tmp_path / "findings-manifest.json").read_bytes().startswith(b"\xef\xbb\xbf")
