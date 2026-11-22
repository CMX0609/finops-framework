"""Framework parameters, read from Lambda environment variables.

template.yaml passes each CloudFormation parameter to the functions as an
environment variable. Values and defaults match design document Section 3.
Profile=TEST sets every hour value to 1 (Plan 6.0_Final, global conventions);
how TEST shortens the day-based grace periods is fixed in Phase 3.
"""
import os
from dataclasses import dataclass

PROFILES = ("STANDARD", "TEST")

# Environment variable -> STANDARD default
DEFAULTS = {
    "PROFILE": "STANDARD",
    "CPU_THRESHOLD": "5",
    "EC2_OBSERVATION_HOURS": "168",
    "RDS_OBSERVATION_HOURS": "168",
    "RDS_RECHECK_HOURS": "24",
    "EBS_GRACE_DAYS": "14",
    "EIP_GRACE_DAYS": "7",
    "RDS_ESCALATE_AFTER_STOPS": "3",
    "SCAN_REGIONS": "ALL",
    "STATE_TABLE_NAME": "finops-resource-state",
}

TEST_HOUR_VALUE = 1


class SettingsError(ValueError):
    """A parameter is missing or out of range. Fails the invocation on purpose."""


@dataclass(frozen=True)
class Settings:
    profile: str
    cpu_threshold: float
    ec2_observation_hours: int
    rds_observation_hours: int
    rds_recheck_hours: int
    ebs_grace_days: int
    eip_grace_days: int
    rds_escalate_after_stops: int
    scan_regions: tuple | None  # None means every enabled region
    state_table_name: str
    home_region: str

    @property
    def is_test(self):
        return self.profile == "TEST"


def _int(env, name, minimum=1):
    raw = env.get(name, DEFAULTS[name])
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise SettingsError(f"{name} must be an integer, got {raw!r}") from None
    if value < minimum:
        raise SettingsError(f"{name} must be at least {minimum}, got {value}")
    return value


def _regions(raw):
    raw = (raw or "").strip()
    if raw == "" or raw.upper() == "ALL":
        return None
    regions = tuple(dict.fromkeys(r.strip() for r in raw.split(",") if r.strip()))
    if not regions:
        raise SettingsError("SCAN_REGIONS is empty")
    return regions


def load_settings(env=None):
    """Build Settings from env (default os.environ). Raises SettingsError."""
    env = os.environ if env is None else env
    profile = env.get("PROFILE", DEFAULTS["PROFILE"]).upper()
    if profile not in PROFILES:
        raise SettingsError(f"PROFILE must be one of {PROFILES}, got {profile!r}")

    try:
        cpu = float(env.get("CPU_THRESHOLD", DEFAULTS["CPU_THRESHOLD"]))
    except ValueError:
        raise SettingsError("CPU_THRESHOLD must be a number") from None
    if not 0 < cpu < 100:
        raise SettingsError(f"CPU_THRESHOLD must be between 0 and 100, got {cpu}")

    hours = {name: _int(env, name) for name in
             ("EC2_OBSERVATION_HOURS", "RDS_OBSERVATION_HOURS", "RDS_RECHECK_HOURS")}
    if profile == "TEST":
        hours = {name: TEST_HOUR_VALUE for name in hours}

    home = env.get("AWS_REGION") or env.get("AWS_DEFAULT_REGION")
    if not home:
        raise SettingsError("AWS_REGION is not set")

    return Settings(
        profile=profile,
        cpu_threshold=cpu,
        ec2_observation_hours=hours["EC2_OBSERVATION_HOURS"],
        rds_observation_hours=hours["RDS_OBSERVATION_HOURS"],
        rds_recheck_hours=hours["RDS_RECHECK_HOURS"],
        ebs_grace_days=_int(env, "EBS_GRACE_DAYS"),
        eip_grace_days=_int(env, "EIP_GRACE_DAYS"),
        rds_escalate_after_stops=_int(env, "RDS_ESCALATE_AFTER_STOPS"),
        scan_regions=_regions(env.get("SCAN_REGIONS", DEFAULTS["SCAN_REGIONS"])),
        state_table_name=env.get("STATE_TABLE_NAME", DEFAULTS["STATE_TABLE_NAME"]),
        home_region=home,
    )
