"""Framework parameters, read from Lambda environment variables.

template.yaml passes each CloudFormation parameter to the functions as an
environment variable. Values and defaults match design document Section 3.

Profile=TEST (Plan 6.0_Final, global conventions) sets every hour value to 1.
Phase 3 fixes the rest of TEST (design document Section 3, decided 2026-11-25):
  * EbsGraceDays and EipGraceDays each count as 1 hour, and rejected_until
    uses the same value;
  * approval links last 1 hour instead of 72 (Deviation D8, TEST only).
STANDARD is unchanged: grace periods in days, approval links 72 hours.
"""
import datetime as _dt
import os
from dataclasses import dataclass

from . import constants as c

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
    "MODE": c.MODE_DRY_RUN,                 # R1: dry-run is the deployment default
    "SAFETY_PROFILE": c.SAFETY_LAB,
    "ALLOW_AUTO_DESTRUCTIVE": "false",
}

TEST_HOUR_VALUE = 1
TEST_GRACE = _dt.timedelta(hours=1)          # EbsGraceDays / EipGraceDays under TEST
APPROVAL_LINK_HOURS = 72                     # plan value, STANDARD
TEST_APPROVAL_LINK_HOURS = 1                 # Deviation D8, TEST only
CLAIM_LEASE = _dt.timedelta(minutes=15)      # IN_PROGRESS older than this is a lost lease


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
    mode: str = c.MODE_DRY_RUN
    safety_profile: str = c.SAFETY_LAB
    allow_auto_destructive: bool = False

    @property
    def is_test(self):
        return self.profile == "TEST"

    # ----- Phase 3: time values the remediator uses -----

    @property
    def ebs_grace(self):
        return TEST_GRACE if self.is_test else _dt.timedelta(days=self.ebs_grace_days)

    @property
    def eip_grace(self):
        return TEST_GRACE if self.is_test else _dt.timedelta(days=self.eip_grace_days)

    @property
    def approval_ttl(self):
        """How long an approval link stays valid (72 h, or 1 h under TEST: D8)."""
        hours = TEST_APPROVAL_LINK_HOURS if self.is_test else APPROVAL_LINK_HOURS
        return _dt.timedelta(hours=hours)

    @property
    def claim_lease(self):
        return CLAIM_LEASE

    def claim_delay(self, waste_type):
        """How long after first_seen a DETECTED finding waits before it is claimed.

        EBS and EIP wait out their grace period. EC2 and RDS have no extra
        wait, because the scanner only returns MATCH once the observation
        window has passed. A missing CostCenter tag is fixed at once (R8).
        """
        if waste_type == c.WASTE_EBS_UNATTACHED:
            return self.ebs_grace
        if waste_type == c.WASTE_EIP_UNASSOCIATED:
            return self.eip_grace
        return _dt.timedelta(0)

    def reject_hold(self, waste_type):
        """rejected_until = now + this, after a Reject ("that type's grace period").

        EBS and EIP use their grace period. EC2 and RDS use their observation
        window, so a rejected stop is not asked about again for another
        window. Untagged findings never go through approval.
        """
        if waste_type == c.WASTE_EBS_UNATTACHED:
            return self.ebs_grace
        if waste_type == c.WASTE_EIP_UNASSOCIATED:
            return self.eip_grace
        if waste_type == c.WASTE_EC2_IDLE:
            return _dt.timedelta(hours=self.ec2_observation_hours)
        if waste_type == c.WASTE_RDS_IDLE:
            return _dt.timedelta(hours=self.rds_observation_hours)
        return _dt.timedelta(0)


def _int(env, name, minimum=1):
    raw = env.get(name, DEFAULTS[name])
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise SettingsError(f"{name} must be an integer, got {raw!r}") from None
    if value < minimum:
        raise SettingsError(f"{name} must be at least {minimum}, got {value}")
    return value


def _choice(env, name, allowed):
    value = str(env.get(name, DEFAULTS[name])).strip().upper()
    if value not in allowed:
        raise SettingsError(f"{name} must be one of {allowed}, got {value!r}")
    return value


def _bool(env, name):
    raw = str(env.get(name, DEFAULTS[name])).strip().lower()
    if raw not in ("true", "false"):
        raise SettingsError(f"{name} must be true or false, got {raw!r}")
    return raw == "true"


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
    profile = _choice(env, "PROFILE", PROFILES)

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
        mode=_choice(env, "MODE", c.MODES),
        safety_profile=_choice(env, "SAFETY_PROFILE", c.SAFETY_PROFILES),
        allow_auto_destructive=_bool(env, "ALLOW_AUTO_DESTRUCTIVE"),
    )
