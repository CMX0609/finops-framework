"""finops_common.settings: STANDARD defaults, TEST hour values, validation."""
import pytest

from finops_common.settings import SettingsError, load_settings

BASE = {"AWS_REGION": "ap-southeast-1"}


def test_standard_defaults_match_design_document_section_3():
    s = load_settings(BASE)
    assert (s.profile, s.cpu_threshold) == ("STANDARD", 5.0)
    assert (s.ec2_observation_hours, s.rds_observation_hours, s.rds_recheck_hours) == (168, 168, 24)
    assert (s.ebs_grace_days, s.eip_grace_days, s.rds_escalate_after_stops) == (14, 7, 3)
    assert s.scan_regions is None
    assert s.state_table_name == "finops-resource-state"
    assert s.home_region == "ap-southeast-1"


def test_test_profile_sets_every_hour_value_to_one():
    s = load_settings({**BASE, "PROFILE": "TEST", "EC2_OBSERVATION_HOURS": "168"})
    assert (s.ec2_observation_hours, s.rds_observation_hours, s.rds_recheck_hours) == (1, 1, 1)
    assert s.is_test
    assert s.ebs_grace_days == 14  # day values are fixed in Phase 3


def test_scan_regions_list():
    s = load_settings({**BASE, "SCAN_REGIONS": " ap-southeast-1, us-east-1 ,us-east-1"})
    assert s.scan_regions == ("ap-southeast-1", "us-east-1")
    assert load_settings({**BASE, "SCAN_REGIONS": "ALL"}).scan_regions is None


@pytest.mark.parametrize("env", [
    {"PROFILE": "FAST"},
    {"CPU_THRESHOLD": "0"},
    {"CPU_THRESHOLD": "abc"},
    {"EC2_OBSERVATION_HOURS": "0"},
    {"RDS_ESCALATE_AFTER_STOPS": "three"},
    {"SCAN_REGIONS": ","},
])
def test_invalid_values_raise(env):
    with pytest.raises(SettingsError):
        load_settings({**BASE, **env})


def test_missing_region_raises():
    with pytest.raises(SettingsError):
        load_settings({})
