"""finops_common.prices: table matches the 2026-11-22 snapshot; formulas."""
import json
from pathlib import Path

import pytest

from finops_common import prices as p

SNAPSHOT = Path(__file__).resolve().parent.parent / "docs/evidence/price-snapshot-20261122.json"


def _lookup(item, region):
    """Map a snapshot row name to the module's value."""
    words = item.split()
    if item.startswith("EC2 "):
        return p.EC2_HOURLY[region][words[1]]
    if item.startswith("EBS snapshot"):
        return p.EBS_SNAPSHOT_GB_MONTH[region]
    if item.startswith("EBS "):
        return p.EBS_GB_MONTH[region][words[1]]
    if item.startswith("Public IPv4"):
        return p.PUBLIC_IPV4_HOURLY[region]
    if item.startswith("RDS backup"):
        return p.RDS_BACKUP_GB_MONTH[region]
    if item.startswith("RDS ") and "storage" in item:
        return p.RDS_STORAGE_GB_MONTH[region][words[1]]
    if item.startswith("RDS "):
        engine = {"PostgreSQL": "postgres", "MySQL": "mysql"}[words[2]]
        return p.RDS_HOURLY[region][(words[1], engine)]
    raise KeyError(item)


def test_every_snapshot_row_is_in_the_table():
    snap = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    assert snap["retrieved"] == p.PRICE_DATE
    assert len(snap["rows"]) == 44
    for row in snap["rows"]:
        assert _lookup(row["item"], row["region"]) == pytest.approx(row["usd"]), row["item"]


def test_worked_figures_from_design_document():
    assert p.ec2_instance_monthly("ap-southeast-1", "t3.micro") == pytest.approx(9.636)
    assert p.ebs_volume_monthly("ap-southeast-1", "gp3", 1) == pytest.approx(0.096)
    assert p.eip_monthly("ap-southeast-1") == pytest.approx(3.65)


def test_daily_cost_formula():
    assert p.daily_from_monthly(3.65) == pytest.approx(3.65 * 12 / 365)
    assert p.daily_from_monthly(None) is None


def test_unknown_prices_are_none():
    assert p.ec2_instance_monthly("ap-southeast-1", "x2iedn.32xlarge") is None
    assert p.ec2_instance_monthly("eu-west-1", "t3.micro") is None
    assert p.rds_instance_monthly("ap-southeast-1", "db.t4g.micro", "aurora-postgresql") is None
    assert p.ebs_volume_monthly("ap-southeast-1", "gp3", None) is None


def test_rds_engine_lookup_is_case_insensitive():
    assert p.rds_hourly("us-east-1", "db.t3.micro", "MySQL") == 0.017


def test_monthly_from_daily_reverses_daily_from_monthly():
    from finops_common import prices
    assert prices.monthly_from_daily(prices.daily_from_monthly(0.096)) == 0.096
    assert prices.monthly_from_daily(None) is None
