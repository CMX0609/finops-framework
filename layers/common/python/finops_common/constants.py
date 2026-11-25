"""Names shared by every function, so a typo can't split one status into two.

Values match docs/design-document.md Sections 2.2, 4 and 7.
"""

# ---------- Finding statuses (design document Section 7) ----------
DETECTED = "DETECTED"
EXCLUDED = "EXCLUDED"
RESOLVED = "RESOLVED"
IN_PROGRESS = "IN_PROGRESS"
PENDING_APPROVAL = "PENDING_APPROVAL"
REJECTED = "REJECTED"
SNAPSHOT_PENDING = "SNAPSHOT_PENDING"
REMEDIATED = "REMEDIATED"
FAILED = "FAILED"

STATUSES = frozenset({
    DETECTED, EXCLUDED, RESOLVED, IN_PROGRESS, PENDING_APPROVAL,
    REJECTED, SNAPSHOT_PENDING, REMEDIATED, FAILED,
})

# Statuses only the remediator (or its sweep) moves. Scanners leave them alone.
REMEDIATOR_OWNED = frozenset({IN_PROGRESS, PENDING_APPROVAL, REJECTED, SNAPSHOT_PENDING})

# ---------- Scanner results (design document Section 4.1) ----------
MATCH = "MATCH"
CLEAR = "CLEAR"
UNKNOWN = "UNKNOWN"
SCAN_RESULTS = frozenset({MATCH, CLEAR, UNKNOWN})

# ---------- Waste types (sort key of finops-resource-state, D7) ----------
WASTE_EC2_IDLE = "ec2-idle"
WASTE_EBS_UNATTACHED = "ebs-unattached"
WASTE_EIP_UNASSOCIATED = "eip-unassociated"
WASTE_RDS_IDLE = "rds-idle"
WASTE_UNTAGGED = "untagged"
WASTE_TYPES = frozenset({
    WASTE_EC2_IDLE, WASTE_EBS_UNATTACHED, WASTE_EIP_UNASSOCIATED,
    WASTE_RDS_IDLE, WASTE_UNTAGGED,
})

# Waste types whose REMEDIATED action (a stop) can be undone by a restart, so
# the scanner may move REMEDIATED back to DETECTED or RESOLVED.
RESTARTABLE_WASTE = frozenset({WASTE_EC2_IDLE, WASTE_RDS_IDLE})

# ---------- Resource types ----------
RESOURCE_EC2_INSTANCE = "ec2-instance"
RESOURCE_EBS_VOLUME = "ebs-volume"
RESOURCE_EIP = "eip"
RESOURCE_RDS_INSTANCE = "rds-instance"

# ---------- storage_class values (EC2 scanner) ----------
STORAGE_EBS = "ebs"
STORAGE_LOCAL_NVME = "local-nvme"
STORAGE_INSTANCE_STORE = "instance-store"

# ---------- Control and cost tags (design document Section 2.2) ----------
TAG_EXCLUDE = "finops-exclude"
TAG_TEST = "finops-test"
TAG_COST_CENTER = "CostCenter"
DEFAULT_COST_CENTER = "unassigned"

# ---------- Remediation (design document Sections 2.1 and 8, Phase 3) ----------
MODE_DRY_RUN = "DRY_RUN"
MODE_APPROVAL = "APPROVAL"
MODE_ACTIVE = "ACTIVE"
MODES = (MODE_DRY_RUN, MODE_APPROVAL, MODE_ACTIVE)

SAFETY_LAB = "LAB"
SAFETY_PRODUCTION = "PRODUCTION"
SAFETY_FULL = "FULL"
SAFETY_PROFILES = (SAFETY_LAB, SAFETY_PRODUCTION, SAFETY_FULL)

# Planned actions (what the framework would do for a finding)
ACTION_STOP = "stop"
ACTION_TAG = "tag"
ACTION_SNAPSHOT_AND_DELETE = "snapshot-and-delete"
ACTION_RELEASE = "release"
ACTION_ALERT_ONLY = "alert-only"
DESTRUCTIVE_ACTIONS = frozenset({ACTION_SNAPSHOT_AND_DELETE, ACTION_RELEASE})

# How a planned action may run under the current mode
GATE_NONE = "none"          # alert only, nothing is claimed
GATE_APPROVAL = "approval"  # claim, re-check, then send an approval request
GATE_AUTO = "auto"          # claim, re-check, then act
