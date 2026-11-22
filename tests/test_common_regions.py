"""finops_common.regions: region list and the clean / failed report."""
import pytest

from finops_common.regions import enabled_regions, for_each_region, resolve_regions
from finops_common.settings import load_settings


def test_failed_region_is_reported_and_others_continue(log, capsys):
    def scan(region):
        if region == "us-east-1":
            raise TimeoutError("read timeout")
        return [f"{region}-result"]

    run = for_each_region(["ap-southeast-1", "us-east-1", "eu-west-1"], scan, log)
    assert run.clean_regions == {"ap-southeast-1", "eu-west-1"}
    assert run.failed == {"us-east-1": "TimeoutError: read timeout"}
    assert run.results["eu-west-1"] == ["eu-west-1-result"]
    assert not run.is_clean("us-east-1")
    out = capsys.readouterr().out
    assert '"event": "region_scan_failed"' in out and '"region": "us-east-1"' in out


def test_no_regions_is_an_empty_run(log):
    run = for_each_region([], lambda r: r, log)
    assert run.clean_regions == frozenset() and run.failed == {}


def test_scan_regions_parameter_overrides_discovery():
    s = load_settings({"AWS_REGION": "us-east-1", "SCAN_REGIONS": "us-east-1"})
    assert resolve_regions(s) == ["us-east-1"]


def test_enabled_regions_lists_home_and_second_region(aws):
    regions = enabled_regions("ap-southeast-1")
    assert {"ap-southeast-1", "us-east-1"} <= set(regions)
    assert regions == sorted(regions)


def test_region_discovery_failure_propagates(monkeypatch):
    import finops_common.regions as r

    def boom(_home):
        raise RuntimeError("DescribeRegions denied")

    monkeypatch.setattr(r, "enabled_regions", boom)
    with pytest.raises(RuntimeError):
        resolve_regions(load_settings({"AWS_REGION": "ap-southeast-1"}))
