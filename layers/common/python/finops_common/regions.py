"""Region iterator (closes the region gap from IR Section 4.2.1).

for_each_region() runs a scan function once per region and reports which
regions finished without error. A scanner may only CLEAR findings in a clean
region, so a failed or timed-out API call never resolves anything (UNKNOWN).
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import boto3
from botocore.config import Config

# Short timeouts and bounded retries keep the 120-second scanner timeout safe
# when a region is slow: the region fails and is reported, the run continues.
CLIENT_CONFIG = Config(
    connect_timeout=5,
    read_timeout=20,
    retries={"max_attempts": 3, "mode": "standard"},
)

MAX_WORKERS = 6


def client(service, region, config=CLIENT_CONFIG):
    """New client for one region. A Session per call keeps threads safe."""
    return boto3.session.Session().client(service, region_name=region, config=config)


def enabled_regions(home_region):
    """Regions enabled for this account (opt-in regions only once opted in)."""
    ec2 = client("ec2", home_region)
    # AllRegions=False (the default) returns only regions enabled for the account.
    resp = ec2.describe_regions(AllRegions=False)
    return sorted(r["RegionName"] for r in resp["Regions"]
                  if r.get("OptInStatus", "opt-in-not-required")
                  in ("opt-in-not-required", "opted-in"))


def resolve_regions(settings):
    """ScanRegions if set, otherwise every enabled region.

    An error here propagates and fails the invocation: with no region list,
    nothing may be cleared, and the CloudWatch error alarm should fire.
    """
    if settings.scan_regions:
        return list(settings.scan_regions)
    return enabled_regions(settings.home_region)


@dataclass
class RegionRun:
    """Outcome of one pass over the regions."""
    results: dict = field(default_factory=dict)   # region -> scan function return value
    failed: dict = field(default_factory=dict)    # region -> error text

    @property
    def clean_regions(self):
        """Regions whose scan finished without error. Only these may CLEAR."""
        return frozenset(self.results)

    def is_clean(self, region):
        return region in self.results


def for_each_region(regions, scan_fn, logger, max_workers=MAX_WORKERS):
    """Call scan_fn(region) for every region, in parallel.

    Any exception marks that region failed (logged as a scan warning) and the
    other regions carry on. Returns a RegionRun.
    """
    run = RegionRun()
    if not regions:
        return run

    def _one(region):
        try:
            return region, True, scan_fn(region)
        except Exception as exc:  # noqa: BLE001 - every failure means UNKNOWN for the region
            return region, False, f"{type(exc).__name__}: {exc}"

    with ThreadPoolExecutor(max_workers=min(max_workers, len(regions))) as pool:
        for region, ok, value in pool.map(_one, regions):
            if ok:
                run.results[region] = value
            else:
                run.failed[region] = value
                logger.warning("region_scan_failed", region=region, error=value)

    logger.info("regions_scanned", clean=sorted(run.results), failed=sorted(run.failed))
    return run
