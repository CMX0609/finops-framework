"""Static price table (Plan 6.0_Final decision 12) and the cost formulas.

Copied from design document Section 10, which came from the AWS Price List
API on 2026-11-22 (raw rows: docs/evidence/price-snapshot-20261122.json).
The framework never calls the Pricing API at run time. Scanners, the reporter
and the R13 recovery rate all use this module, so their figures agree.

Linux, shared tenancy, on-demand, RDS Single-AZ, USD. Anything not in the
table returns None ("unknown"): the finding is still recorded, without a cost.
"""

PRICE_DATE = "2026-11-22"
HOURS_PER_MONTH = 730

# EC2 instance, USD per hour
EC2_HOURLY = {
    "ap-southeast-1": {
        "t3.micro": 0.0132, "t3.small": 0.0264, "t3.medium": 0.0528,
        "t3.large": 0.1056, "m5.large": 0.1200, "c5d.large": 0.1120,
    },
    "us-east-1": {
        "t3.micro": 0.0104, "t3.small": 0.0208, "t3.medium": 0.0416,
        "t3.large": 0.0832, "m5.large": 0.0960, "c5d.large": 0.0960,
    },
}

# EBS volume storage, USD per GB-month (gp3 baseline only; io1 excludes IOPS)
EBS_GB_MONTH = {
    "ap-southeast-1": {"gp3": 0.096, "gp2": 0.120, "io1": 0.138,
                       "st1": 0.054, "sc1": 0.018, "standard": 0.080},
    "us-east-1": {"gp3": 0.080, "gp2": 0.100, "io1": 0.125,
                  "st1": 0.045, "sc1": 0.015, "standard": 0.050},
}

# EBS snapshot, standard tier, USD per GB-month
EBS_SNAPSHOT_GB_MONTH = {"ap-southeast-1": 0.050, "us-east-1": 0.050}

# Public IPv4 address, USD per hour (same rate idle or in use since Feb 2024)
PUBLIC_IPV4_HOURLY = {"ap-southeast-1": 0.005, "us-east-1": 0.005}

# RDS instance, Single-AZ, USD per hour, keyed by (instance class, engine)
RDS_HOURLY = {
    "ap-southeast-1": {
        ("db.t4g.micro", "postgres"): 0.025, ("db.t4g.micro", "mysql"): 0.025,
        ("db.t3.micro", "postgres"): 0.028, ("db.t3.micro", "mysql"): 0.026,
    },
    "us-east-1": {
        ("db.t4g.micro", "postgres"): 0.016, ("db.t4g.micro", "mysql"): 0.016,
        ("db.t3.micro", "postgres"): 0.018, ("db.t3.micro", "mysql"): 0.017,
    },
}

# RDS storage, Single-AZ, USD per GB-month
RDS_STORAGE_GB_MONTH = {
    "ap-southeast-1": {"gp2": 0.138, "gp3": 0.138},
    "us-east-1": {"gp2": 0.115, "gp3": 0.115},
}

# RDS backup and snapshot storage beyond the free allocation, USD per GB-month.
# PROVISIONAL (design document Section 10, open issue 5).
RDS_BACKUP_GB_MONTH = {"ap-southeast-1": 0.095, "us-east-1": 0.095}


# ---------- Formulas (design document Section 10) ----------

def monthly_from_hourly(hourly):
    """Monthly cost of an hourly resource: hourly price x 730."""
    return None if hourly is None else hourly * HOURS_PER_MONTH


def monthly_from_storage(price_gb_month, size_gib):
    """Monthly cost of storage: price per GB-month x size in GiB."""
    if price_gb_month is None or size_gib is None:
        return None
    return price_gb_month * float(size_gib)     # size may come back from DynamoDB as Decimal


def daily_from_monthly(monthly):
    """est_daily_cost_usd: monthly cost x 12 / 365, rounded to 6 places."""
    return None if monthly is None else round(monthly * 12 / 365, 6)


def monthly_from_daily(daily):
    """Back to a monthly figure for digests and findings: daily x 365 / 12, 4 places."""
    return None if daily is None else round(float(daily) * 365 / 12, 4)


# ---------- Lookups (None when the table has no price) ----------

def ec2_hourly(region, instance_type):
    return EC2_HOURLY.get(region, {}).get(instance_type)


def ebs_gb_month(region, volume_type):
    return EBS_GB_MONTH.get(region, {}).get(volume_type)


def rds_hourly(region, instance_class, engine):
    return RDS_HOURLY.get(region, {}).get((instance_class, (engine or "").lower()))


def rds_storage_gb_month(region, storage_type):
    return RDS_STORAGE_GB_MONTH.get(region, {}).get(storage_type)


# ---------- Monthly cost per resource ----------

def ec2_instance_monthly(region, instance_type):
    """Instance hours only. The EBS root volume keeps billing while stopped."""
    return monthly_from_hourly(ec2_hourly(region, instance_type))


def ebs_volume_monthly(region, volume_type, size_gib):
    return monthly_from_storage(ebs_gb_month(region, volume_type), size_gib)


def ebs_snapshot_monthly(region, size_gib):
    """Upper bound: snapshot storage is charged only for the blocks used."""
    return monthly_from_storage(EBS_SNAPSHOT_GB_MONTH.get(region), size_gib)


def eip_monthly(region):
    return monthly_from_hourly(PUBLIC_IPV4_HOURLY.get(region))


def rds_instance_monthly(region, instance_class, engine):
    """Instance hours only. Storage keeps billing while the instance is stopped."""
    return monthly_from_hourly(rds_hourly(region, instance_class, engine))


def rds_storage_monthly(region, storage_type, size_gib):
    return monthly_from_storage(rds_storage_gb_month(region, storage_type), size_gib)


def rds_snapshot_monthly(region, size_gib):
    return monthly_from_storage(RDS_BACKUP_GB_MONTH.get(region), size_gib)


# ---------- Savings once an action has removed the waste (Section 10, R13) ----------
# Monthly USD, rounded to 4 places. None when the table has no price, so a
# saving is never guessed. The remediator stores the figure on the record and
# in findings/; the reporter and the recovery rate read it back from there.

def _saving(value):
    return None if value is None else round(max(value, 0.0), 4)


def saving_stop(est_daily_cost_usd):
    """Stopping EC2 or RDS: instance hours only (the scanners' est_daily_cost_usd).
    The EBS root volume and RDS storage keep billing while stopped."""
    return _saving(monthly_from_daily(est_daily_cost_usd))


def saving_ebs_delete(region, volume_type, size_gib):
    """Deleting an EBS volume: its storage, minus the snapshot kept (upper bound)."""
    volume = ebs_volume_monthly(region, volume_type, size_gib)
    snapshot = ebs_snapshot_monthly(region, size_gib)
    if volume is None or snapshot is None:
        return None
    return _saving(volume - snapshot)


def saving_eip_release(region):
    """Releasing an Elastic IP: the public IPv4 charge."""
    return _saving(eip_monthly(region))


def saving_rds_delete(region, instance_class, engine, storage_type, size_gib):
    """Snapshot-and-delete of RDS: instance hours plus storage, minus the final snapshot."""
    instance = rds_instance_monthly(region, instance_class, engine)
    storage = rds_storage_monthly(region, storage_type, size_gib)
    snapshot = rds_snapshot_monthly(region, size_gib)
    if instance is None or storage is None or snapshot is None:
        return None
    return _saving(instance + storage - snapshot)
