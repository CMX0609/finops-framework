"""finops_common.settings: STANDARD defaults, TEST hour values, validation."""
import datetime as dt

import pytest

from finops_common import constants as c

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
    assert s.ebs_grace_days == 14  # raw parameter kept; TEST shortens the timedelta below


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
    {"MODE": "LIVE"},
    {"SAFETY_PROFILE": "OPEN"},
    {"ALLOW_AUTO_DESTRUCTIVE": "yes"},
])
def test_invalid_values_raise(env):
    with pytest.raises(SettingsError):
        load_settings({**BASE, **env})


def test_missing_region_raises():
    with pytest.raises(SettingsError):
        load_settings({})


# ---------------------------------------------------------- Phase 3 ----

H = dt.timedelta(hours=1)


def test_phase3_defaults_are_dry_run_lab_no_auto_destructive():
    s = load_settings(BASE)
    assert (s.mode, s.safety_profile, s.allow_auto_destructive) == ("DRY_RUN", "LAB", False)


def test_phase3_values_parse_case_insensitively():
    s = load_settings({**BASE, "MODE": "active", "SAFETY_PROFILE": "production",
                       "ALLOW_AUTO_DESTRUCTIVE": "TRUE"})
    assert (s.mode, s.safety_profile, s.allow_auto_destructive) == ("ACTIVE", "PRODUCTION", True)


def test_standard_grace_periods_and_link_lifetime():
    s = load_settings(BASE)
    assert s.ebs_grace == dt.timedelta(days=14)
    assert s.eip_grace == dt.timedelta(days=7)
    assert s.approval_ttl == dt.timedelta(hours=72)
    assert s.claim_lease == dt.timedelta(minutes=15)


def test_test_profile_grace_is_one_hour_and_links_last_one_hour_d8():
    s = load_settings({**BASE, "PROFILE": "TEST"})
    assert s.ebs_grace == s.eip_grace == H
    assert s.approval_ttl == H                          # Deviation D8
    assert s.claim_lease == dt.timedelta(minutes=15)    # the lease is not a TEST value


@pytest.mark.parametrize("profile, waste, delay, hold", [
    ("STANDARD", c.WASTE_EBS_UNATTACHED, dt.timedelta(days=14), dt.timedelta(days=14)),
    ("STANDARD", c.WASTE_EIP_UNASSOCIATED, dt.timedelta(days=7), dt.timedelta(days=7)),
    ("STANDARD", c.WASTE_EC2_IDLE, dt.timedelta(0), dt.timedelta(hours=168)),
    ("STANDARD", c.WASTE_RDS_IDLE, dt.timedelta(0), dt.timedelta(hours=168)),
    ("STANDARD", c.WASTE_UNTAGGED, dt.timedelta(0), dt.timedelta(0)),
    ("TEST", c.WASTE_EBS_UNATTACHED, H, H),
    ("TEST", c.WASTE_EIP_UNASSOCIATED, H, H),
    ("TEST", c.WASTE_EC2_IDLE, dt.timedelta(0), H),
    ("TEST", c.WASTE_RDS_IDLE, dt.timedelta(0), H),
])
def test_claim_delay_and_reject_hold_per_waste_type(profile, waste, delay, hold):
    s = load_settings({**BASE, "PROFILE": profile})
    assert s.claim_delay(waste) == delay
    assert s.reject_hold(waste) == hold
