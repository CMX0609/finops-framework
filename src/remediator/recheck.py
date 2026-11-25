"""Live re-check (Plan 6.0_Final, Phase 3, step 4): read the resource again just
before acting, with the scanners' three results.

    MATCH    the waste condition still holds: the action may go ahead (or an
             approval request is sent).
    CLEAR    it has gone (attached, associated, stopped, deleted, busy,
             tagged): the record becomes RESOLVED.
    UNKNOWN  can't be sure (API error, missing metrics, transitional state,
             resource now tagged finops-exclude=true): the record returns to
             DETECTED and nothing is done.

The rules copy the scanners (design document Sections 13.1-13.5), so a
resource the scanner matched is judged the same way here:
  ebs-unattached    volume still 'available'
  eip-unassociated  still no AssociationId; Route 53 read for an A record
                    (dns_referenced). A failed Route 53 read is UNKNOWN
  ec2-idle          running, average CPU under CpuThreshold over
                    Ec2ObservationHours, at least half the periods present
  rds-idle          available, 0 connections and CPU under threshold over
                    RdsObservationHours, or RdsRecheckHours once the framework
                    has stopped it before (stop_cycles > 0)
  untagged          CostCenter still absent or blank

Read-only: every call here is a Describe, List or GetMetricData call.
"""
import datetime as dt
from dataclasses import dataclass, field

from botocore.exceptions import ClientError, BotoCoreError

from finops_common import constants as c
from finops_common.regions import client

ROUTE53_REGION = "us-east-1"
MIN_COVERAGE = 0.5
EC2_INACTIVE = frozenset({"stopping", "stopped", "shutting-down", "terminated"})
RDS_INACTIVE = frozenset({"stopped", "stopping", "deleting"})

NOT_FOUND = {
    "InvalidVolume.NotFound", "InvalidInstanceID.NotFound", "InvalidAllocationID.NotFound",
    "InvalidAddress.NotFound", "DBInstanceNotFound", "DBInstanceNotFoundFault",
}


@dataclass
class Recheck:
    result: str
    reason: str
    tags: dict = field(default_factory=dict)
    facts: dict = field(default_factory=dict)

    @property
    def test_tagged(self):
        return self.tags.get(c.TAG_TEST, "").lower() == "true"

    def as_audit(self):
        return {"result": self.result, "reason": self.reason, **self.facts}


def _tags(pairs):
    return {t["Key"]: t["Value"] for t in pairs or []}


def resource_id(arn):
    return arn.rsplit("/", 1)[-1] if "/" in arn else arn.rsplit(":", 1)[-1]


def _code(err):
    return err.response.get("Error", {}).get("Code", "") if isinstance(err, ClientError) else ""


def metric_period(hours):
    return 300 if hours <= 24 else 3600


def _metric_values(cw, queries, start, end):
    values = {q["Id"]: [] for q in queries}
    token = None
    while True:
        kwargs = {"MetricDataQueries": queries, "StartTime": start, "EndTime": end,
                  "ScanBy": "TimestampAscending"}
        if token:
            kwargs["NextToken"] = token
        resp = cw.get_metric_data(**kwargs)
        for r in resp.get("MetricDataResults", []):
            values[r["Id"]].extend(r.get("Values", []))
        token = resp.get("NextToken")
        if not token:
            return values


def _query(qid, namespace, name, dim_name, dim_value, period, stat):
    return {"Id": qid, "ReturnData": True, "MetricStat": {
        "Metric": {"Namespace": namespace, "MetricName": name,
                   "Dimensions": [{"Name": dim_name, "Value": dim_value}]},
        "Period": period, "Stat": stat}}


# ------------------------------------------------------------ per type ----

def _ebs(record, settings, now):
    vol_id = resource_id(record["resource_arn"])
    resp = client("ec2", record["region"]).describe_volumes(VolumeIds=[vol_id])
    vols = resp.get("Volumes", [])
    if not vols:
        return Recheck(c.CLEAR, "volume no longer exists")
    vol = vols[0]
    tags = _tags(vol.get("Tags"))
    facts = {"state": vol["State"], "size_gib": vol.get("Size")}
    if vol["State"] == "available":
        return Recheck(c.MATCH, "volume still available (unattached)", tags, facts)
    return Recheck(c.CLEAR, f"volume {vol['State']}", tags, facts)


def dns_names_for(ip):
    """A record names pointing at ip, across every hosted zone. Raises on error."""
    r53 = client("route53", ROUTE53_REGION)
    names = set()
    for page in r53.get_paginator("list_hosted_zones").paginate():
        for zone in page["HostedZones"]:
            for rpage in r53.get_paginator("list_resource_record_sets").paginate(HostedZoneId=zone["Id"]):
                for rrset in rpage["ResourceRecordSets"]:
                    if rrset["Type"] == "A" and any(rr["Value"] == ip for rr in rrset.get("ResourceRecords", [])):
                        names.add(rrset["Name"])
    return sorted(names)


def _eip(record, settings, now):
    ident = resource_id(record["resource_arn"])
    ec2 = client("ec2", record["region"])
    if ident.startswith("eipalloc-"):
        addrs = ec2.describe_addresses(AllocationIds=[ident]).get("Addresses", [])
    else:
        addrs = ec2.describe_addresses(PublicIps=[ident]).get("Addresses", [])
    if not addrs:
        return Recheck(c.CLEAR, "address no longer allocated")
    addr = addrs[0]
    tags = _tags(addr.get("Tags"))
    facts = {"public_ip": addr["PublicIp"]}
    if addr.get("AssociationId"):
        return Recheck(c.CLEAR, f"associated ({addr['AssociationId']})", tags, facts)
    try:
        names = dns_names_for(addr["PublicIp"])
    except (ClientError, BotoCoreError) as err:
        return Recheck(c.UNKNOWN, f"Route 53 lookup failed: {_code(err) or err}", tags, facts)
    facts["dns_referenced"] = bool(names)
    if names:
        facts["dns_records"] = names
    return Recheck(c.MATCH, "no AssociationId" + (f"; A record {names[0]} points at it" if names else ""),
                   tags, facts)


def _ec2(record, settings, now):
    inst_id = resource_id(record["resource_arn"])
    resp = client("ec2", record["region"]).describe_instances(InstanceIds=[inst_id])
    insts = [i for r in resp.get("Reservations", []) for i in r["Instances"]]
    if not insts:
        return Recheck(c.CLEAR, "instance no longer exists")
    inst = insts[0]
    tags = _tags(inst.get("Tags"))
    state = inst["State"]["Name"]
    facts = {"state": state}
    if state in EC2_INACTIVE:
        return Recheck(c.CLEAR, f"instance {state}", tags, facts)
    if state != "running":
        return Recheck(c.UNKNOWN, f"instance {state}", tags, facts)

    hours = settings.ec2_observation_hours
    window = dt.timedelta(hours=hours)
    if now - inst["LaunchTime"] < window:
        return Recheck(c.UNKNOWN, f"running for less than the {hours} h window", tags, facts)
    period = metric_period(hours)
    expected = int(window.total_seconds() // period)
    try:
        vals = _metric_values(client("cloudwatch", record["region"]),
                              [_query("cpu", "AWS/EC2", "CPUUtilization", "InstanceId", inst_id, period, "Average")],
                              now - window, now)["cpu"]
    except (ClientError, BotoCoreError) as err:
        return Recheck(c.UNKNOWN, f"GetMetricData failed: {_code(err) or err}", tags, facts)
    if not vals or len(vals) < expected * MIN_COVERAGE:
        return Recheck(c.UNKNOWN, f"missing metric data ({len(vals)} of {expected} periods)", tags, facts)
    avg = sum(vals) / len(vals)
    facts.update(cpu_average=round(avg, 3), judged_over_hours=hours)
    if avg < settings.cpu_threshold:
        return Recheck(c.MATCH, f"average CPU {avg:.2f}% < {settings.cpu_threshold}% over {hours} h", tags, facts)
    return Recheck(c.CLEAR, f"average CPU {avg:.2f}% >= {settings.cpu_threshold}%", tags, facts)


def _rds(record, settings, now):
    db_id = resource_id(record["resource_arn"])
    dbs = client("rds", record["region"]).describe_db_instances(DBInstanceIdentifier=db_id).get("DBInstances", [])
    if not dbs:
        return Recheck(c.CLEAR, "DB instance no longer exists")
    db = dbs[0]
    tags = _tags(db.get("TagList"))
    status = db["DBInstanceStatus"]
    facts = {"status": status}
    if status in RDS_INACTIVE:
        return Recheck(c.CLEAR, f"status {status}", tags, facts)
    if status != "available":
        return Recheck(c.UNKNOWN, f"status {status}", tags, facts)

    restarted = int(record.get("stop_cycles", 0)) > 0
    hours = settings.rds_recheck_hours if restarted else settings.rds_observation_hours
    window = dt.timedelta(hours=hours)
    period = metric_period(hours)
    expected = int(window.total_seconds() // period)
    try:
        vals = _metric_values(client("cloudwatch", record["region"]), [
            _query("conn", "AWS/RDS", "DatabaseConnections", "DBInstanceIdentifier", db_id, period, "Maximum"),
            _query("cpu", "AWS/RDS", "CPUUtilization", "DBInstanceIdentifier", db_id, period, "Average"),
        ], now - window, now)
    except (ClientError, BotoCoreError) as err:
        return Recheck(c.UNKNOWN, f"GetMetricData failed: {_code(err) or err}", tags, facts)
    conn, cpu = vals["conn"], vals["cpu"]
    if not conn or not cpu or len(cpu) < expected * MIN_COVERAGE:
        return Recheck(c.UNKNOWN, f"missing metric data ({len(cpu)} of {expected} periods)", tags, facts)
    max_conn, avg_cpu = max(conn), sum(cpu) / len(cpu)
    facts.update(max_connections=max_conn, cpu_average=round(avg_cpu, 3), judged_over_hours=hours)
    if max_conn == 0 and avg_cpu < settings.cpu_threshold:
        return Recheck(c.MATCH, f"0 connections, average CPU {avg_cpu:.2f}% over {hours} h", tags, facts)
    return Recheck(c.CLEAR, f"max connections {max_conn:g}, average CPU {avg_cpu:.2f}%", tags, facts)


def _untagged(record, settings, now):
    rtype, region = record["resource_type"], record["region"]
    ident = resource_id(record["resource_arn"])
    ec2 = client("ec2", region)
    if rtype == c.RESOURCE_EC2_INSTANCE:
        insts = [i for r in ec2.describe_instances(InstanceIds=[ident]).get("Reservations", [])
                 for i in r["Instances"]]
        if not insts or insts[0]["State"]["Name"] in ("shutting-down", "terminated"):
            return Recheck(c.CLEAR, "instance no longer exists")
        tags = _tags(insts[0].get("Tags"))
    elif rtype == c.RESOURCE_EBS_VOLUME:
        vols = ec2.describe_volumes(VolumeIds=[ident]).get("Volumes", [])
        if not vols:
            return Recheck(c.CLEAR, "volume no longer exists")
        tags = _tags(vols[0].get("Tags"))
    elif rtype == c.RESOURCE_EIP:
        key = {"AllocationIds": [ident]} if ident.startswith("eipalloc-") else {"PublicIps": [ident]}
        addrs = ec2.describe_addresses(**key).get("Addresses", [])
        if not addrs:
            return Recheck(c.CLEAR, "address no longer allocated")
        tags = _tags(addrs[0].get("Tags"))
    elif rtype == c.RESOURCE_RDS_INSTANCE:
        dbs = client("rds", region).describe_db_instances(DBInstanceIdentifier=ident).get("DBInstances", [])
        if not dbs or dbs[0]["DBInstanceStatus"] == "deleting":
            return Recheck(c.CLEAR, "DB instance no longer exists")
        tags = _tags(dbs[0].get("TagList"))
    else:
        return Recheck(c.UNKNOWN, f"unknown resource_type {rtype!r}")
    value = tags.get(c.TAG_COST_CENTER, "")
    if value.strip():
        return Recheck(c.CLEAR, f"{c.TAG_COST_CENTER}={value}", tags)
    return Recheck(c.MATCH, f"{c.TAG_COST_CENTER} still missing", tags)


CHECKS = {
    c.WASTE_EBS_UNATTACHED: _ebs,
    c.WASTE_EIP_UNASSOCIATED: _eip,
    c.WASTE_EC2_IDLE: _ec2,
    c.WASTE_RDS_IDLE: _rds,
    c.WASTE_UNTAGGED: _untagged,
}


def recheck(record, settings, now):
    """Live re-check of one record. Never raises for an AWS error: that is UNKNOWN."""
    try:
        result = CHECKS[record["waste_type"]](record, settings, now)
    except ClientError as err:
        if _code(err) in NOT_FOUND:
            return Recheck(c.CLEAR, f"resource no longer exists ({_code(err)})")
        return Recheck(c.UNKNOWN, f"AWS error: {_code(err) or err}")
    except BotoCoreError as err:
        return Recheck(c.UNKNOWN, f"AWS error: {err}")
    if result.result != c.UNKNOWN and result.tags.get(c.TAG_EXCLUDE, "").lower() == "true":
        # The scanner will record it as EXCLUDED; the remediator never touches it.
        return Recheck(c.UNKNOWN, f"now tagged {c.TAG_EXCLUDE}=true", result.tags, result.facts)
    return result
