"""State-store helpers for finops-resource-state.

Enforces two rules from the design document:

* Section 7, the transition table: a record only ever moves along TRANSITIONS.
  Asking for any other move is a programming error and raises.
* Section 6, the conditional-write rule: a new record is a PutItem with
  attribute_not_exists(resource_arn); every other write is an UpdateItem
  conditioned on the status the writer just read. A failed condition means
  another function moved the record first. It is logged as skipped, never
  raised, so it never trips the CloudWatch error alarms.

Key (Deviation D7): partition resource_arn + sort waste_type. Every GetItem and
UpdateItem passes both.

Scanners describe each resource they evaluate as an Observation and call
StateStore.record(). decide() turns (current record, observation) into the
one write the transition table allows, or no write at all.
"""
import datetime as _dt
from dataclasses import dataclass, field
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Attr, Key
from botocore.exceptions import ClientError

from . import constants as c

STATUS_INDEX = "status-index"

SCANNER = "scanner"
REMEDIATOR = "remediator"
SWEEP = "sweep"

# (from, to) -> who may make the move. None is "no record yet".
# One row per line of design document Section 7.
TRANSITIONS = {
    (None, c.DETECTED): {SCANNER},
    (None, c.EXCLUDED): {SCANNER},
    (c.DETECTED, c.EXCLUDED): {SCANNER},
    (c.EXCLUDED, c.DETECTED): {SCANNER},
    (c.DETECTED, c.RESOLVED): {SCANNER},
    (c.RESOLVED, c.DETECTED): {SCANNER},
    (c.DETECTED, c.IN_PROGRESS): {REMEDIATOR},
    (c.IN_PROGRESS, c.RESOLVED): {REMEDIATOR},
    (c.IN_PROGRESS, c.DETECTED): {REMEDIATOR, SWEEP},
    (c.IN_PROGRESS, c.PENDING_APPROVAL): {REMEDIATOR},
    (c.IN_PROGRESS, c.SNAPSHOT_PENDING): {REMEDIATOR},
    (c.IN_PROGRESS, c.REMEDIATED): {REMEDIATOR},
    (c.IN_PROGRESS, c.FAILED): {REMEDIATOR},
    (c.PENDING_APPROVAL, c.IN_PROGRESS): {REMEDIATOR},
    (c.PENDING_APPROVAL, c.REJECTED): {REMEDIATOR},
    (c.PENDING_APPROVAL, c.DETECTED): {SWEEP},
    (c.REJECTED, c.DETECTED): {SWEEP},
    (c.SNAPSHOT_PENDING, c.REMEDIATED): {REMEDIATOR},
    (c.SNAPSHOT_PENDING, c.RESOLVED): {REMEDIATOR},
    (c.SNAPSHOT_PENDING, c.FAILED): {REMEDIATOR},
    (c.REMEDIATED, c.DETECTED): {SCANNER},
    (c.REMEDIATED, c.RESOLVED): {SCANNER},
    (c.FAILED, c.DETECTED): {SCANNER},
}

MAX_FAILURES = 2  # failure_count at which a FAILED record is held


class InvalidTransition(ValueError):
    """A write that the transition table does not allow."""


def check_transition(from_status, to_status, actor):
    """Raise InvalidTransition unless actor may move from_status -> to_status.

    A same-status write (from == to) is a refresh, such as a scanner updating
    last_seen on a DETECTED record or the remediator renewing claimed_at, and
    is allowed for any existing status.
    """
    if to_status not in c.STATUSES:
        raise InvalidTransition(f"unknown status {to_status!r}")
    if from_status is not None and from_status == to_status:
        return
    actors = TRANSITIONS.get((from_status, to_status))
    if not actors or actor not in actors:
        raise InvalidTransition(f"{actor} may not move {from_status} -> {to_status}")


# ---------- Time and number helpers ----------

def utc_now():
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0)


def iso(ts):
    """ISO 8601 UTC with a Z suffix, seconds precision (sorts as text)."""
    return ts.astimezone(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(text):
    return _dt.datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=_dt.timezone.utc)


def to_dynamo(value):
    """DynamoDB needs Decimal, not float. Converts nested values too."""
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, dict):
        return {k: to_dynamo(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_dynamo(v) for v in value]
    return value


def record_key(resource_arn, waste_type):
    return {"resource_arn": resource_arn, "waste_type": waste_type}


# ---------- What a scanner saw ----------

@dataclass
class Observation:
    """One scanner's view of one resource for one waste type.

    result    MATCH, CLEAR or UNKNOWN (design document Section 4.1). CLEAR may
              only be produced for a region whose scan finished cleanly.
    excluded  resource carries finops-exclude=true.
    active    resource is running / available. For a REMEDIATED ec2-idle or
              rds-idle record this separates "stopped by the framework, still
              stopped" (no change) from "running again" (re-judged).
    attributes extra fields to store, e.g. storage_class, dns_referenced.
    """
    resource_arn: str
    waste_type: str
    resource_type: str
    region: str
    result: str
    excluded: bool = False
    active: bool = True
    est_daily_cost_usd: float | None = None
    attributes: dict = field(default_factory=dict)
    reason: str = ""

    def __post_init__(self):
        if self.result not in c.SCAN_RESULTS:
            raise ValueError(f"result must be MATCH, CLEAR or UNKNOWN, got {self.result!r}")
        if self.waste_type not in c.WASTE_TYPES:
            raise ValueError(f"unknown waste_type {self.waste_type!r}")


@dataclass(frozen=True)
class Decision:
    """The single write decide() allows. op is 'create', 'update' or 'none'."""
    op: str
    to_status: str | None = None
    note: str = ""
    restart_first_seen: bool = False
    clear_alerted: bool = False
    hits: str = "keep"          # keep, one, bump, reset
    bump_stop_cycles: bool = False
    clear_restarted: bool = False


def _none(note):
    return Decision("none", note=note)


def decide(existing, obs):
    """Pure function: which scanner write does the transition table allow?

    existing is the item as read (None if no record). No AWS calls here, so
    every branch is unit-testable.
    """
    if obs.result == c.UNKNOWN:
        return _none("unknown result, record unchanged")

    status = existing.get("status") if existing else None
    match = obs.result == c.MATCH

    if status is None:
        if not match:
            return _none("no finding")
        if obs.excluded:
            return Decision("create", c.EXCLUDED, "first match on excluded resource", hits="one")
        return Decision("create", c.DETECTED, "first match", hits="one")

    if status == c.DETECTED:
        if obs.excluded:
            return Decision("update", c.EXCLUDED, "resource now excluded")
        if match:
            return Decision("update", c.DETECTED, "still matching", hits="bump")
        return Decision("update", c.RESOLVED, "condition gone", hits="reset")

    if status == c.EXCLUDED:
        if not obs.excluded and match:
            return Decision("update", c.DETECTED, "exclusion removed, still matching",
                            clear_alerted=True, hits="one")
        return _none("excluded")

    if status == c.RESOLVED:
        if match and not obs.excluded:
            return Decision("update", c.DETECTED, "matching again",
                            restart_first_seen=True, clear_alerted=True, hits="one")
        return _none("resolved")

    if status == c.REMEDIATED:
        if obs.waste_type not in c.RESTARTABLE_WASTE:
            return _none("remediated, not restartable")
        if not obs.active:
            return _none("remediated, still stopped or gone")
        if obs.excluded:
            return _none("remediated, now excluded")
        if match:
            return Decision("update", c.DETECTED, "restarted and still idle",
                            clear_alerted=True, hits="one",
                            bump_stop_cycles=obs.waste_type == c.WASTE_RDS_IDLE,
                            clear_restarted=True)
        return Decision("update", c.RESOLVED, "restarted and busy",
                        hits="reset", clear_restarted=True)

    if status == c.FAILED:
        failures = int(existing.get("failure_count", 0))
        if failures >= MAX_FAILURES:
            return _none(f"failed {failures} times, held for manual reset")
        if match and not obs.excluded and failures == 1:
            return Decision("update", c.DETECTED, "one retry after failure", hits="one")
        return _none("failed")

    if status in c.REMEDIATOR_OWNED:
        return _none(f"{status} is moved by the remediator only")

    return _none(f"unhandled status {status}")


# ---------- The store ----------

class StateStore:
    def __init__(self, table_name, logger, dynamodb=None):
        self._table = (dynamodb or boto3.resource("dynamodb")).Table(table_name)
        self._log = logger

    @property
    def table(self):
        return self._table

    def get(self, resource_arn, waste_type):
        """Strongly consistent read, so the condition below uses fresh status."""
        resp = self._table.get_item(Key=record_key(resource_arn, waste_type),
                                    ConsistentRead=True)
        return resp.get("Item")

    # ----- scanner entry point -----

    _MISSING = object()

    def record(self, obs, existing=_MISSING, now=None):
        """Apply one Observation. Returns a short outcome label.

        Labels: 'created:<STATUS>', '<FROM>-><TO>', 'refreshed:<STATUS>',
        'unchanged', 'skipped' (lost a conditional write).
        """
        now = now or utc_now()
        if existing is StateStore._MISSING:
            existing = self.get(obs.resource_arn, obs.waste_type)
        d = decide(existing, obs)
        base = {"resource_arn": obs.resource_arn, "waste_type": obs.waste_type,
                "region": obs.region}

        if d.op == "none":
            if obs.result == c.UNKNOWN:
                self._log.warning("scan_unknown", **base, reason=obs.reason)
            else:
                self._log.debug("state_unchanged", **base, note=d.note)
            return "unchanged"

        if d.op == "create":
            check_transition(None, d.to_status, SCANNER)
            item = {
                **record_key(obs.resource_arn, obs.waste_type),
                "resource_type": obs.resource_type,
                "region": obs.region,
                "status": d.to_status,
                "first_seen": iso(now),
                "last_seen": iso(now),
                "consecutive_hits": 1,
                "failure_count": 0,
                **obs.attributes,
            }
            if obs.est_daily_cost_usd is not None:
                item["est_daily_cost_usd"] = obs.est_daily_cost_usd
            if obs.waste_type in c.RESTARTABLE_WASTE:
                item["stop_cycles"] = 0
            ok = self.put_new(item)
            label = f"created:{d.to_status}" if ok else "skipped"
            self._log.info("state_write", **base, outcome=label, note=d.note)
            return label

        # update
        from_status = existing["status"]
        sets = {"resource_type": obs.resource_type, "region": obs.region, **obs.attributes}
        removes = []
        increments = {}
        if obs.est_daily_cost_usd is not None:
            sets["est_daily_cost_usd"] = obs.est_daily_cost_usd
        if obs.result == c.MATCH:
            sets["last_seen"] = iso(now)
        if d.restart_first_seen:
            sets["first_seen"] = iso(now)
        if d.clear_alerted:
            removes.append("alerted_at")
        if d.clear_restarted:
            removes.append("restarted_at")
        if d.hits == "one":
            sets["consecutive_hits"] = 1
        elif d.hits == "reset":
            sets["consecutive_hits"] = 0
        elif d.hits == "bump":
            increments["consecutive_hits"] = 1
        if d.bump_stop_cycles:
            increments["stop_cycles"] = 1

        ok = self.transition(obs.resource_arn, obs.waste_type, from_status, d.to_status,
                             actor=SCANNER, set_attrs=sets, remove_attrs=removes,
                             increments=increments)
        if not ok:
            label = "skipped"
        elif from_status == d.to_status:
            label = f"refreshed:{d.to_status}"
        else:
            label = f"{from_status}->{d.to_status}"
        self._log.info("state_write", **base, outcome=label, note=d.note)
        return label

    # ----- conditional writes (used by scanners and, in Phase 3, the remediator) -----

    def put_new(self, item):
        """PutItem only if no record exists for this (resource_arn, waste_type)."""
        try:
            self._table.put_item(Item=to_dynamo(item),
                                 ConditionExpression="attribute_not_exists(resource_arn)")
            return True
        except ClientError as err:
            if _is_condition_failure(err):
                self._log.info("conditional_write_skipped", resource_arn=item["resource_arn"],
                               waste_type=item["waste_type"], expected="no record")
                return False
            raise

    def transition(self, resource_arn, waste_type, from_status, to_status, actor,
                   set_attrs=None, remove_attrs=(), increments=None,
                   extra_condition=None, extra_values=None, extra_names=None):
        """UpdateItem conditioned on status = from_status (plus extra_condition).

        Checks the transition table first. Returns True if written, False if
        the condition failed (another function moved the record first).
        extra_condition is a raw expression string ANDed on, for guards such
        as attribute_not_exists(alerted_at); its placeholders go in
        extra_values / extra_names.
        """
        check_transition(from_status, to_status, actor)
        set_attrs = {k: v for k, v in (set_attrs or {}).items() if k not in ("resource_arn", "waste_type")}
        names = {"#status": "status"}
        values = {":from": from_status}
        set_parts = []
        if to_status != from_status:
            values[":to"] = to_status
            set_parts.append("#status = :to")
        remove_parts = []

        for i, (name, value) in enumerate(set_attrs.items()):
            if name == "status":
                continue
            if value is None:
                remove_attrs = [*remove_attrs, name]
                continue
            names[f"#s{i}"] = name
            values[f":s{i}"] = to_dynamo(value)
            set_parts.append(f"#s{i} = :s{i}")
        for i, (name, amount) in enumerate((increments or {}).items()):
            names[f"#n{i}"] = name
            values[f":n{i}"] = amount
            values.setdefault(":zero", 0)
            set_parts.append(f"#n{i} = if_not_exists(#n{i}, :zero) + :n{i}")
        for i, name in enumerate(dict.fromkeys(remove_attrs)):
            names[f"#r{i}"] = name
            remove_parts.append(f"#r{i}")

        expr = []
        if set_parts:
            expr.append("SET " + ", ".join(set_parts))
        if remove_parts:
            expr.append("REMOVE " + ", ".join(remove_parts))
        if not expr:
            return True  # nothing to write

        condition = "#status = :from"
        if extra_condition:
            condition = f"({condition}) AND ({extra_condition})"
            values.update(to_dynamo(extra_values or {}))
            names.update(extra_names or {})

        try:
            self._table.update_item(
                Key=record_key(resource_arn, waste_type),
                UpdateExpression=" ".join(expr),
                ConditionExpression=condition,
                ExpressionAttributeNames=names,
                ExpressionAttributeValues=values,
            )
            return True
        except ClientError as err:
            if _is_condition_failure(err):
                self._log.info("conditional_write_skipped", resource_arn=resource_arn,
                               waste_type=waste_type, expected=from_status, wanted=to_status,
                               actor=actor)
                return False
            raise

    def mark_restarted(self, resource_arn, waste_type, now=None):
        """Set restarted_at once on a REMEDIATED record that is running again."""
        now = now or utc_now()
        return self.transition(
            resource_arn, waste_type, c.REMEDIATED, c.REMEDIATED, actor=SCANNER,
            set_attrs={"restarted_at": iso(now)},
            extra_condition="attribute_not_exists(#ra)", extra_names={"#ra": "restarted_at"},
        )

    # ----- remediator (Phase 3). Same conditional-write rule as the scanners -----

    def mark_alerted(self, item, now=None):
        """Step 2: set alerted_at on a DETECTED record only if it is still empty.

        Two remediator runs at once can both read the record, but only one
        wins this write, so each finding is alerted once per appearance.
        """
        now = now or utc_now()
        return self.transition(
            item["resource_arn"], item["waste_type"], c.DETECTED, c.DETECTED, actor=REMEDIATOR,
            set_attrs={"alerted_at": iso(now)},
            extra_condition="attribute_not_exists(#al)", extra_names={"#al": "alerted_at"},
        )

    def claim(self, item, now=None):
        """Step 3: DETECTED -> IN_PROGRESS with claimed_at (the 15-minute lease).

        Also conditioned on rejected_until being absent or past, so a record
        rejected between the read and this write is not claimed.
        """
        now = now or utc_now()
        return self.transition(
            item["resource_arn"], item["waste_type"], c.DETECTED, c.IN_PROGRESS, actor=REMEDIATOR,
            set_attrs={"claimed_at": iso(now)},
            extra_condition="attribute_not_exists(#ru) OR #ru <= :now",
            extra_names={"#ru": "rejected_until"}, extra_values={":now": iso(now)},
        )

    def sweep(self, now=None, lease=_dt.timedelta(minutes=15), token_exists=None):
        """Step 1 of every scheduled run: return stuck records to DETECTED.

        * IN_PROGRESS whose claimed_at is older than lease (lost lease).
        * REJECTED whose rejected_until has passed.
        * PENDING_APPROVAL whose approval_expires_at has passed, or whose
          approval_token is not in finops-approvals (token_exists(token) is
          False). approval_token and approval_expires_at are cleared.

        Each write is also conditioned on the attribute that made it due, so a
        record refreshed in between is left alone. token_exists may be None
        (only expiry is checked) and may raise: that record is then skipped
        and logged, never reset on an error. Returns counts per reason.
        """
        now = now or utc_now()
        counts = {"lease_expired": 0, "rejection_ended": 0, "approval_expired": 0,
                  "token_missing": 0, "skipped": 0}

        for item in self.query_status(c.IN_PROGRESS):
            claimed = item.get("claimed_at")
            if claimed and parse_iso(claimed) > now - lease:
                continue
            ok = self._sweep_write(item, c.IN_PROGRESS, ["claimed_at"], "claimed_at", claimed)
            counts["lease_expired" if ok else "skipped"] += 1

        for item in self.query_status(c.REJECTED):
            until = item.get("rejected_until")
            if until and parse_iso(until) > now:
                continue
            ok = self._sweep_write(item, c.REJECTED, [], "rejected_until", until)
            counts["rejection_ended" if ok else "skipped"] += 1

        for item in self.query_status(c.PENDING_APPROVAL):
            token = item.get("approval_token")
            expires = item.get("approval_expires_at")
            if not token or not expires or parse_iso(expires) <= now:
                reason = "approval_expired"
            else:
                if token_exists is None:
                    continue
                try:
                    if token_exists(token):
                        continue
                except Exception as err:  # noqa: BLE001 - an error must never reset a record
                    self._log.warning("sweep_token_check_failed", resource_arn=item["resource_arn"],
                                      waste_type=item["waste_type"], error=str(err))
                    counts["skipped"] += 1
                    continue
                reason = "token_missing"
            ok = self._sweep_write(item, c.PENDING_APPROVAL,
                                   ["approval_token", "approval_expires_at"], "approval_token", token)
            counts[reason if ok else "skipped"] += 1

        self._log.info("sweep_done", **counts)
        return counts

    def _sweep_write(self, item, from_status, removes, guard_name, guard_value):
        if guard_value is None:
            extra = "attribute_not_exists(#g)"
            values = None
        else:
            extra = "#g = :g"
            values = {":g": guard_value}
        ok = self.transition(
            item["resource_arn"], item["waste_type"], from_status, c.DETECTED, actor=SWEEP,
            remove_attrs=removes, extra_condition=extra,
            extra_names={"#g": guard_name}, extra_values=values,
        )
        if ok:
            self._log.info("sweep_reset", resource_arn=item["resource_arn"],
                           waste_type=item["waste_type"], from_status=from_status)
        return ok

    # ----- reads -----

    def query_status(self, status, waste_type=None, region=None):
        """Every record with this status, via status-index (oldest last_seen first)."""
        kwargs = {"IndexName": STATUS_INDEX, "KeyConditionExpression": Key("status").eq(status)}
        filt = None
        if waste_type:
            filt = Attr("waste_type").eq(waste_type)
        if region:
            filt = Attr("region").eq(region) if filt is None else filt & Attr("region").eq(region)
        if filt is not None:
            kwargs["FilterExpression"] = filt
        items = []
        while True:
            resp = self._table.query(**kwargs)
            items.extend(resp.get("Items", []))
            if "LastEvaluatedKey" not in resp:
                return items
            kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]

    def reconcile_missing(self, waste_type, seen_arns, clean_regions, now=None):
        """CLEAR every DETECTED record of this waste type that the scan didn't see.

        Covers resources that no longer exist or no longer appear in a filtered
        Describe call (an attached volume, an associated address). Only records
        in clean_regions are touched, so a failed region keeps its records.
        seen_arns must hold every resource the scanner evaluated, whatever its
        result, so an UNKNOWN resource is never cleared here.
        Returns the number of records moved to RESOLVED.
        """
        seen = set(seen_arns)
        moved = 0
        for item in self.query_status(c.DETECTED, waste_type=waste_type):
            if item["region"] not in clean_regions or item["resource_arn"] in seen:
                continue
            obs = Observation(
                resource_arn=item["resource_arn"], waste_type=waste_type,
                resource_type=item["resource_type"], region=item["region"],
                result=c.CLEAR, active=False, reason="not found in a clean scan",
            )
            if self.record(obs, existing=item, now=now) == f"{c.DETECTED}->{c.RESOLVED}":
                moved += 1
        return moved


def _is_condition_failure(err):
    return err.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException"
