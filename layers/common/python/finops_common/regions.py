"""Region iterator (closes the region gap from IR Section 4.2.1).

for_each_region() runs a scan function once per region and reports which
regions finished without error. A scanner may only CLEAR findings in a clean
region, so a failed or timed-out API call never resolves anything (UNKNOWN).
"""
import threading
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


# One Session for the whole invocation. Each Session parses its own copy of a
# service's API model, and the EC2 model is very large: a Session per region
# peaked at about 600 MB over 17 regions and was killed at the 256 MB limit
# (Step 2.3 smoke test). With one Session every client shares one parsed model.
# A Session is not thread-safe for creating clients, so creation is locked;
# the clients themselves are thread-safe.
_SESSION = None
_SESSION_LOCK = threading.Lock()


def _session():
    global _SESSION
    if _SESSION is None:
        _SESSION = boto3.session.Session()
    return _SESSION


def client(service, region, config=CLIENT_CONFIG):
    """Client for one region, created from the shared Session."""
    with _SESSION_LOCK:
        return _session().client(service, region_name=region, config=config)


def reset_session():
    """Drop the shared Session (tests use this so each moto context starts fresh)."""
    global _SESSION
    with _SESSION_LOCK:
        _SESSION = None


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
