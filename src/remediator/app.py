"""finops-remediator (Plan 6.0_Final, Phase 3).

Two kinds of invocation:

Scheduled run ({"source": "schedule"}, or a manual invoke)
  1. Sweep.   Stale claims (15 minutes), ended rejections, and expired or
              token-less approvals go back to DETECTED. The token check is a
              GetItem on finops-approvals.
  2. Alert.   Every DETECTED record with no alerted_at is marked with a
              conditional write only one run can win; those records go into
              one digest email to finops-alerts, in every mode.
  3. Claim.   APPROVAL and ACTIVE: each due record whose planned action can
              run (gate approval or auto) moves to IN_PROGRESS with a
              conditional write. DRY_RUN never claims.
  4. Re-check, then act or request. Live re-check: CLEAR -> RESOLVED,
              UNKNOWN -> DETECTED with no action. MATCH with gate approval ->
              token into finops-approvals, approval email, then one state
              write sets PENDING_APPROVAL, approval_token and
              approval_expires_at. MATCH with gate auto -> the action now
              (actions.py): stop and tag -> REMEDIATED, EBS snapshot ->
              SNAPSHOT_PENDING, release -> REMEDIATED, an AWS error -> FAILED
              with failure_count + 1 and an alert.
  5. Finish deletes.  For each SNAPSHOT_PENDING record (not one this run just
              snapshotted): refresh claimed_at with a conditional write, read
              the snapshot. completed and the volume still available ->
              DeleteVolume -> REMEDIATED; volume reattached or gone ->
              RESOLVED, snapshot kept; snapshot error or missing -> FAILED.
  6. Record.  findings/ file (always) and one remediation-audit/ record per decision.

Decision run ({"source": "approval-handler", "token": ..., "decision": ...})
  Sent by finops-approval-handler after it has verified the HMAC and consumed
  the token. One resource only, no digest. Reject: PENDING_APPROVAL ->
  REJECTED with rejected_until. Approve: PENDING_APPROVAL -> IN_PROGRESS,
  live re-check, then the action.

Step 3.6 adds the actions and ACTIVE. Destructive actions (snapshot-and-delete,
release) still go through approval in ACTIVE unless AllowAutoDestructive=true,
and RDS deletion and a local-NVMe stop always do (plans.plan_action).
"""
import json
import os
import uuid

import boto3

from finops_common import constants as c
from finops_common import prices, tokens
from finops_common.approvals import ApprovalStore
from finops_common.log import get_logger
from finops_common.plans import is_due, needs_alert, plan_action
from finops_common.settings import load_settings
from finops_common.state import REMEDIATOR, StateStore, iso, utc_now
from finops_common.text import sns_subject

try:                                    # package import in the unit tests
    from . import actions
    from . import recheck as live
except ImportError:                     # flat module in the Lambda package
    import actions
    import recheck as live

COMPONENT = "remediator"
ACTOR = "finops-remediator"
DECISIONS = ("approve", "reject")
MAX_FAILURES = 2           # state.MAX_FAILURES: at this failure_count the record is held


# ---------------------------------------------------------------- helpers ----

def resource_id(arn):
    """vol-0abc from .../volume/vol-0abc, mydb from arn:aws:rds:...:db:mydb."""
    return arn.rsplit("/", 1)[-1] if "/" in arn else arn.rsplit(":", 1)[-1]


def monthly_cost(record):
    """Estimated monthly cost of the finding. Untagged findings carry their
    resource's own cost as untagged_daily_cost_usd (spend with no owner)."""
    daily = record.get("est_daily_cost_usd")
    if record.get("waste_type") == c.WASTE_UNTAGGED:
        daily = record.get("untagged_daily_cost_usd", daily)
    return prices.monthly_from_daily(daily)


def date_prefix(prefix, now):
    return f"{prefix}/year={now:%Y}/month={now:%m}/day={now:%d}/"


def _json(obj):
    return json.dumps(obj, default=str, sort_keys=True)


def _short(token):
    """Enough of a token to match log lines, never enough to use it."""
    return (token or "")[:6]


class Env:
    """Resource names from the function's environment (template.yaml)."""

    def __init__(self, env=None):
        env = os.environ if env is None else env
        self.alerts_topic_arn = env["ALERTS_TOPIC_ARN"]
        self.audit_bucket = env["AUDIT_BUCKET"]
        self.reports_bucket = env["REPORTS_BUCKET"]
        # Step 3.5b. Optional so a DRY_RUN-only deployment still runs.
        self.approvals_topic_arn = env.get("APPROVALS_TOPIC_ARN")
        self.approvals_table = env.get("APPROVALS_TABLE")
        self.signing_key_secret_arn = env.get("SIGNING_KEY_SECRET_ARN")
        self.approval_url = env.get("APPROVAL_URL")


# --------------------------------------------------------------- shared ----

class Run:
    """What scheduled and decision runs share: re-check, request, records."""

    trigger = "schedule"
    file_prefix = "run"

    def __init__(self, settings, store, log, env, sns=None, s3=None, approvals=None,
                 key=None, now=None, run_id=None):
        self.s = settings
        self.store = store
        self.log = log
        self.env = env
        self.sns = sns or boto3.client("sns")
        self.s3 = s3 or boto3.client("s3")
        self.approvals = approvals
        if self.approvals is None and env.approvals_table:
            self.approvals = ApprovalStore(env.approvals_table, log)
        self._key = key
        self.now = now or utc_now()
        self.run_id = run_id or uuid.uuid4().hex[:12]
        self.findings = []
        self.audits = []
        self.errors = 0
        self.counts = {"claimed": 0, "requested": 0, "resolved": 0, "unknown": 0, "held": 0,
                       "acted": 0, "snapshots_started": 0, "volumes_deleted": 0, "failed": 0,
                       "refused": 0, "snapshots_waiting": 0}
        self.snapshotted = set()   # (arn, waste) snapshotted in this run: step 5 leaves them

    # ----- signing key -----
    def key(self):
        if self._key is None:
            self._key = tokens.load_key(self.env.signing_key_secret_arn)
        return self._key

    # ----- after a claim: live re-check, then request or act -----
    def recheck_and_continue(self, item, status_before):
        """item is now IN_PROGRESS under our claim. Never raises for AWS errors."""
        rc = live.recheck(item, self.s, self.now)
        if rc.result == c.CLEAR:
            self._finish(item, c.RESOLVED, "resolved-on-recheck", rc, status_before,
                         set_attrs={"consecutive_hits": 0})
            self.counts["resolved"] += 1
            return
        if rc.result == c.UNKNOWN:
            self._finish(item, c.DETECTED, "recheck-unknown", rc, status_before)
            self.counts["unknown"] += 1
            return

        current = dict(item)
        if "dns_referenced" in rc.facts:
            current["dns_referenced"] = rc.facts["dns_referenced"]
        plan = plan_action(current, self.s, test_tagged=rc.test_tagged)
        if plan.gate == c.GATE_NONE:
            hold = self.now + self.s.reject_hold(item["waste_type"])
            self._finish(item, c.DETECTED, c.ACTION_ALERT_ONLY, rc, status_before, plan=plan,
                         set_attrs={"hold_until": iso(hold), "hold_reason": plan.reason})
            self.counts["held"] += 1
            return
        if plan.gate == c.GATE_APPROVAL and status_before == c.DETECTED:
            self.request(item, rc, plan)
            return
        # Approved (status_before PENDING_APPROVAL) or automatic (gate auto): act now.
        out = actions.execute(plan.action, current, rc, self.now, self.run_id)
        self.apply(item, out, rc=rc, plan=plan, status_before=status_before)

    # ----- after an action: one state write, then the records -----
    def apply(self, item, out, rc=None, plan=None, status_before=c.IN_PROGRESS,
              from_status=c.IN_PROGRESS, resource_before=None):
        """Move the record from from_status to out.status and record what was done.

        REMEDIATED stores action_taken, remediated_at and est_monthly_saving_usd
        (Section 10). SNAPSHOT_PENDING keeps the claim (claimed_at = now) for step 5.
        FAILED adds 1 to failure_count, stores last_error and sends an alert.
        """
        arn, waste = item["resource_arn"], item["waste_type"]
        sets, removes, increments = dict(out.set_attrs), [], {}
        if out.status == c.SNAPSHOT_PENDING:
            sets["claimed_at"] = iso(self.now)
        else:
            removes.append("claimed_at")
        if out.status == c.REMEDIATED:
            sets.update(action_taken=plan.action if plan else out.action, remediated_at=iso(self.now))
            if out.saving is not None:
                sets["est_monthly_saving_usd"] = out.saving
        elif out.status == c.RESOLVED:
            sets["consecutive_hits"] = 0
        elif out.status == c.FAILED:
            increments["failure_count"] = 1
            sets.update(last_error=out.error, failed_at=iso(self.now))
        ok = self.store.transition(arn, waste, from_status, out.status, actor=REMEDIATOR,
                                   set_attrs=sets, remove_attrs=removes, increments=increments)
        if not ok and out.api_calls:
            # The resource was changed but the record no longer shows our claim.
            # Rare (the lease is 15 minutes), so fail the run and let the alarm say so.
            self.errors += 1
            self.log.error("state_write_lost_after_action", resource_arn=arn, waste_type=waste,
                           intended=out.status, action=out.action)
        elif not ok:
            self.log.warning("claim_lost_before_finish", resource_arn=arn, waste_type=waste,
                             intended=out.status)

        if ok:
            if out.status == c.REMEDIATED:
                self.counts["acted"] += 1
                if out.action == "volume-deleted":
                    self.counts["volumes_deleted"] += 1
            elif out.status == c.SNAPSHOT_PENDING:
                self.counts["acted"] += 1
                self.counts["snapshots_started"] += 1
                self.snapshotted.add((arn, waste))
            elif out.status == c.RESOLVED:
                self.counts["resolved"] += 1
            elif out.status == c.FAILED:
                self.counts["failed"] += 1
                self._alert_failure(item, out, plan, int(item.get("failure_count", 0)) + 1)
            elif out.status == c.DETECTED:
                self.counts["refused"] += 1
        self.log.info("action_outcome", resource_arn=arn, waste_type=waste, action=out.action,
                      status=out.status if ok else "write-lost", snapshot_id=out.snapshot_id,
                      api_calls=out.api_calls, error=out.error or None)
        if resource_before is None and rc is not None:
            resource_before = rc.facts
        self._touch(item, status_before, out.status if ok else from_status, action=out.action,
                    plan=plan, rc=rc, note=out.note,
                    saving=out.saving if (ok and out.status == c.REMEDIATED) else 0.0,
                    snapshot_id=out.snapshot_id, resource_before=resource_before,
                    resource_after=out.after, api_calls=out.api_calls, error=out.error)

    def _alert_failure(self, item, out, plan, failures):
        rid = resource_id(item["resource_arn"])
        action = plan.action if plan else out.action
        if failures >= MAX_FAILURES:
            nxt = (f"failure_count is now {failures}: the record stays FAILED until it is reset by hand. "
                   "Nothing more will be tried.")
        else:
            nxt = ("If the scanner still finds the waste on its next run, the record returns to DETECTED "
                   "for one retry.")
        lines = [
            "The FinOps framework could not complete an action.",
            "",
            f"Resource:  {rid}  [{item['waste_type']}]  {item.get('region', '?')}",
            f"Action:    {action}",
            f"Error:     {out.error}",
            f"Failures:  {failures}",
        ]
        if out.snapshot_id:
            lines.append(f"Snapshot:  {out.snapshot_id} (kept)")
        lines += [
            f"Mode: {self.s.mode}   Safety profile: {self.s.safety_profile}   Run: {self.run_id}",
            "",
            nxt,
            "",
            f"ARN: {item['resource_arn']}",
        ]
        try:
            self.sns.publish(TopicArn=self.env.alerts_topic_arn,
                             Subject=sns_subject(f"[finops] Action failed: {action} {rid}"),
                             Message="\n".join(lines))
            self.log.info("failure_alert_sent", resource_arn=item["resource_arn"], failures=failures)
        except Exception:  # noqa: BLE001 - the record is FAILED anyway; make the run fail so the alarm fires
            self.errors += 1
            self.log.error("failure_alert_failed", exc_info=True, resource_arn=item["resource_arn"])

    def request(self, item, rc, plan):
        """Token into finops-approvals, email to the approver, then PENDING_APPROVAL."""
        arn, waste = item["resource_arn"], item["waste_type"]
        token = tokens.new_token()
        expires = self.now + self.s.approval_ttl
        try:
            signature = tokens.sign(self.key(), token)
            self.approvals.create(token, arn, waste, plan.action, expires, now=self.now)
            link = tokens.approval_link(self.env.approval_url, token, signature)
            self._publish_request(item, rc, plan, link, expires)
        except Exception:  # noqa: BLE001 - give the claim back, fail the run at the end
            self.errors += 1
            self.log.error("approval_request_failed", exc_info=True, resource_arn=arn, waste_type=waste)
            self._finish(item, c.DETECTED, "request-failed", rc, c.DETECTED, plan=plan)
            return
        ok = self.store.transition(
            arn, waste, c.IN_PROGRESS, c.PENDING_APPROVAL, actor=REMEDIATOR,
            set_attrs={"approval_token": token, "approval_expires_at": iso(expires)},
            remove_attrs=["claimed_at", "hold_until", "hold_reason"])
        if not ok:
            # Our lease was swept first. The link will be refused: the record
            # no longer carries this token.
            self.log.warning("approval_request_lease_lost", resource_arn=arn, waste_type=waste,
                             token=_short(token))
        self.counts["requested"] += 1
        self._touch(item, c.DETECTED, c.PENDING_APPROVAL if ok else c.DETECTED,
                    action="approval-requested", plan=plan, rc=rc,
                    note=f"link expires {iso(expires)}")

    def _publish_request(self, item, rc, plan, link, expires):
        rid = resource_id(item["resource_arn"])
        cost = monthly_cost(item)
        subject = f"[finops] Approval needed: {plan.action} {rid}"
        lines = [
            "The FinOps framework asks for your approval before it acts.",
            "",
            f"Resource:     {rid}  [{item['waste_type']}]  {item.get('region', '?')}",
            f"Action:       {plan.action}",
            f"Why:          {plan.reason}",
            f"Re-check:     {rc.result} - {rc.reason}",
            f"Est. monthly cost: {'unknown' if cost is None else f'USD {cost:.2f}'}",
            f"Mode: {self.s.mode}   Safety profile: {self.s.safety_profile}   Profile: {self.s.profile}",
        ]
        if plan.warning:
            lines += ["", f"WARNING: {plan.warning}"]
        lines += [
            "",
            "Open this link, then press Approve or Reject on the page:",
            link,
            "",
            f"The link expires at {iso(expires)} (UTC) and works once. Opening it changes nothing;",
            "only the button does. The framework re-checks the resource again before it acts.",
            "",
            f"ARN: {item['resource_arn']}",
        ]
        self.sns.publish(TopicArn=self.env.approvals_topic_arn, Subject=sns_subject(subject),
                         Message="\n".join(lines))
        self.log.info("approval_request_sent", resource_arn=item["resource_arn"],
                      waste_type=item["waste_type"], action=plan.action)

    def _finish(self, item, to_status, action, rc, status_before, plan=None, set_attrs=None, note=""):
        """IN_PROGRESS -> to_status, releasing the claim."""
        ok = self.store.transition(
            item["resource_arn"], item["waste_type"], c.IN_PROGRESS, to_status, actor=REMEDIATOR,
            set_attrs=set_attrs, remove_attrs=["claimed_at"])
        if not ok:
            self.log.warning("claim_lost_before_finish", resource_arn=item["resource_arn"],
                             waste_type=item["waste_type"], intended=to_status)
        self._touch(item, status_before, to_status if ok else c.IN_PROGRESS, action=action,
                    plan=plan, rc=rc, note=note or (rc.reason if rc else ""))

    # ----- records -----
    def _touch(self, item, before, after, action, plan=None, rc=None, note="", saving=0.0,
               snapshot_id=None, resource_before=None, resource_after=None, api_calls=None, error=""):
        cost = monthly_cost(item)
        line = {
            "run_id": self.run_id, "timestamp": iso(self.now),
            "resource_arn": item["resource_arn"], "resource_id": resource_id(item["resource_arn"]),
            "waste_type": item["waste_type"], "region": item.get("region"),
            "status_before": before, "status_after": after,
            "action": action, "planned_action": plan.action if plan else None,
            "gate": plan.gate if plan else None,
            "mode": self.s.mode, "safety_profile": self.s.safety_profile,
            "est_monthly_cost_usd": cost,
            # Saving counts only once an action has removed the waste (R13):
            # REMEDIATED lines carry it, every other line 0 (None if no price).
            "est_monthly_saving_usd": saving,
            "snapshot_id": snapshot_id,
        }
        self.findings.append(line)
        before_doc = {"status": before}
        after_doc = {"status": after}
        if resource_before:
            before_doc["resource"] = resource_before
        if resource_after:
            after_doc["resource"] = resource_after
        self.audits.append({
            **{k: line[k] for k in ("resource_arn", "waste_type", "region", "mode", "safety_profile",
                                    "action", "planned_action", "gate", "timestamp", "run_id",
                                    "est_monthly_saving_usd")},
            "actor": ACTOR,
            "trigger": self.trigger,
            "profile": self.s.profile,
            "live_recheck": rc.as_audit() if rc else None,
            "before": before_doc,
            "after": after_doc,
            "snapshot_id": snapshot_id,
            "api_calls": api_calls or [],     # request IDs match the CloudTrail events
            "error": error or None,
            "note": note,
        })

    def record(self):
        findings_key = (f"{date_prefix('findings', self.now)}{self.file_prefix}-"
                        f"{self.now:%Y%m%dT%H%M%SZ}-{self.run_id}.jsonl")
        body = "".join(_json(line) + "\n" for line in self.findings)
        self.s3.put_object(Bucket=self.env.reports_bucket, Key=findings_key,
                           Body=body.encode(), ContentType="application/x-ndjson")
        for i, audit in enumerate(self.audits):
            key = (f"{date_prefix('remediation-audit', self.now)}{self.now:%Y%m%dT%H%M%SZ}-"
                   f"{self.run_id}-{i:03d}-{resource_id(audit['resource_arn'])}-{audit['waste_type']}.json")
            self.s3.put_object(Bucket=self.env.audit_bucket, Key=key,
                               Body=_json(audit).encode(), ContentType="application/json")
        return findings_key


# ------------------------------------------------------- scheduled run ----

class ScheduledRun(Run):
    trigger = "schedule"
    file_prefix = "run"

    # ----- step 1 -----
    def sweep(self):
        before = {s: {self._key_of(i): i for i in self.store.query_status(s)}
                  for s in (c.IN_PROGRESS, c.REJECTED, c.PENDING_APPROVAL)}
        token_exists = self.approvals.exists if self.approvals else None
        counts = self.store.sweep(now=self.now, lease=self.s.claim_lease, token_exists=token_exists)
        if sum(v for k, v in counts.items() if k != "skipped"):
            for status, items in before.items():
                for key, item in items.items():
                    after = self.store.get(*key)
                    if after and after.get("status") == c.DETECTED:
                        self._touch(item, status, c.DETECTED, action="sweep-reset",
                                    note=f"sweep returned {status} to DETECTED")
        return counts

    @staticmethod
    def _key_of(item):
        return item["resource_arn"], item["waste_type"]

    # ----- step 2 -----
    def alert(self):
        won = []
        for item in self.store.query_status(c.DETECTED):
            if not needs_alert(item):
                continue
            if self.store.mark_alerted(item, now=self.now):
                won.append((item, plan_action(item, self.s)))
        if not won:
            self.log.info("digest_skipped", reason="no new findings")
            return 0
        try:
            self._publish_digest(won)
        except Exception:
            # Undo our alerted_at so the next run alerts these findings again.
            for item, _plan in won:
                self.store.transition(
                    item["resource_arn"], item["waste_type"], c.DETECTED, c.DETECTED,
                    actor=REMEDIATOR, remove_attrs=["alerted_at"],
                    extra_condition="#al = :al", extra_names={"#al": "alerted_at"},
                    extra_values={":al": iso(self.now)})
            raise
        for item, plan in won:
            self._touch(item, c.DETECTED, c.DETECTED, action=c.ACTION_ALERT_ONLY, plan=plan,
                        note=plan.reason)
        return len(won)

    def _publish_digest(self, won):
        n = len(won)
        subject = f"[finops] {n} new finding{'s' if n != 1 else ''} - {self.s.mode} ({self.s.safety_profile})"
        lines = [
            f"FinOps framework digest, run {self.run_id} at {iso(self.now)}",
            f"Mode: {self.s.mode}   Safety profile: {self.s.safety_profile}   "
            f"Profile: {self.s.profile}   AllowAutoDestructive: {str(self.s.allow_auto_destructive).lower()}",
            "",
        ]
        total = 0.0
        for i, (item, plan) in enumerate(won, 1):
            cost = monthly_cost(item)
            total += cost or 0
            if self.s.mode == c.MODE_DRY_RUN:
                follow = f"would {plan.action} (no action in DRY_RUN)"
            elif plan.gate == c.GATE_NONE:
                # open issue 18: no "alert-only (alert only)" when the plan itself is alert-only
                follow = "alert only" if plan.action == c.ACTION_ALERT_ONLY else f"{plan.action} (alert only)"
            elif plan.gate == c.GATE_AUTO:
                follow = f"{plan.action} (automatic, after a live re-check)"
            else:
                follow = f"{plan.action} via approval"
            lines += [
                f"{i}. {resource_id(item['resource_arn'])}  [{item['waste_type']}]  {item.get('region', '?')}",
                f"   Est. monthly cost: {'unknown' if cost is None else f'USD {cost:.2f}'}",
                f"   Action that would follow: {follow}",
                f"   Why: {plan.reason}",
            ]
            if plan.warning:
                lines.append(f"   Warning: {plan.warning}")
            lines += [f"   ARN: {item['resource_arn']}", ""]
        lines.append(f"Total est. monthly cost of these findings: USD {total:.2f}")
        self.sns.publish(TopicArn=self.env.alerts_topic_arn, Subject=sns_subject(subject),
                         Message="\n".join(lines))
        self.log.info("digest_sent", findings=len(won), est_monthly_cost_usd=round(total, 4))

    # ----- steps 3 and 4 -----
    def claim_and_act(self):
        """Claim every due record whose action can run, then re-check and act or request."""
        if self.s.mode == c.MODE_DRY_RUN:
            return
        for item in self.store.query_status(c.DETECTED):
            plan = plan_action(item, self.s)
            if not is_due(item, self.s, self.now, plan):      # gate none is never due
                continue
            if not self.store.claim(item, now=self.now):
                continue
            self.counts["claimed"] += 1
            self.recheck_and_continue(item, c.DETECTED)

    # ----- step 5 -----
    def finish_snapshots(self):
        """For each SNAPSHOT_PENDING record: refresh the claim, then check its snapshot.

        A snapshot started in this run is left for a later run (Section 8:
        "delete on a later run once the snapshot completes"). DRY_RUN deletes
        nothing, so pending snapshots simply wait.
        """
        for item in self.store.query_status(c.SNAPSHOT_PENDING):
            key = self._key_of(item)
            if key in self.snapshotted:
                continue
            if self.s.mode == c.MODE_DRY_RUN:
                self.log.info("finish_held", resource_arn=key[0], reason="DRY_RUN deletes nothing")
                continue
            old = item.get("claimed_at")
            guard = ("attribute_not_exists(#ca)", None) if old is None else ("#ca = :ca", {":ca": old})
            if not self.store.transition(key[0], key[1], c.SNAPSHOT_PENDING, c.SNAPSHOT_PENDING,
                                         actor=REMEDIATOR, set_attrs={"claimed_at": iso(self.now)},
                                         extra_condition=guard[0], extra_names={"#ca": "claimed_at"},
                                         extra_values=guard[1]):
                continue                        # another run is finishing this one
            self._finish_one(item)

    def _finish_one(self, item):
        arn, region, sid = item["resource_arn"], item["region"], item.get("snapshot_id")
        try:
            state, progress, snap_tags = actions.snapshot_status(region, sid)
        except Exception as err:  # noqa: BLE001 - can't tell: wait for the next run
            self.log.warning("snapshot_check_failed", resource_arn=arn, snapshot_id=sid, error=str(err))
            self.counts["snapshots_waiting"] += 1
            return
        snap_doc = {"snapshot_id": sid, "snapshot_state": state, "snapshot_progress": progress}
        if state == "pending":
            self.log.info("snapshot_pending", resource_arn=arn, snapshot_id=sid, progress=progress)
            self.counts["snapshots_waiting"] += 1
            return
        if state != "completed":                           # error, or deleted by someone
            out = actions.Outcome(c.FAILED, "snapshot-failed", note=f"snapshot {sid} is {state}",
                                  error=f"snapshot {sid} state {state}", snapshot_id=sid)
            self.apply(item, out, status_before=c.SNAPSHOT_PENDING, from_status=c.SNAPSHOT_PENDING,
                       resource_before=snap_doc)
            return

        rc = live.recheck(item, self.s, self.now)
        if rc.result == c.CLEAR:
            out = actions.Outcome(c.RESOLVED, "resolved-snapshot-kept", snapshot_id=sid,
                                  note=f"{rc.reason}; snapshot {sid} kept, volume not deleted")
        elif rc.result == c.UNKNOWN:
            if rc.tags.get(c.TAG_EXCLUDE, "").lower() != "true":
                self.log.warning("finish_recheck_unknown", resource_arn=arn, reason=rc.reason)
                self.counts["snapshots_waiting"] += 1
                return
            # Choice: an exclusion added after the snapshot ends the remediation.
            out = actions.Outcome(c.RESOLVED, "resolved-excluded-snapshot-kept", snapshot_id=sid,
                                  note=f"now tagged {c.TAG_EXCLUDE}=true; snapshot {sid} kept, volume not deleted")
        else:
            plan = plan_action(item, self.s, test_tagged=rc.test_tagged)
            if plan.action != c.ACTION_SNAPSHOT_AND_DELETE or plan.gate == c.GATE_NONE:
                self.log.warning("delete_held", resource_arn=arn, snapshot_id=sid, reason=plan.reason)
                self.counts["snapshots_waiting"] += 1
                return
            out = actions.delete_volume(item, sid, snap_tags)
            self.apply(item, out, rc=rc, plan=plan, status_before=c.SNAPSHOT_PENDING,
                       from_status=c.SNAPSHOT_PENDING, resource_before={**rc.facts, **snap_doc})
            return
        self.apply(item, out, rc=rc, status_before=c.SNAPSHOT_PENDING, from_status=c.SNAPSHOT_PENDING,
                   resource_before={**rc.facts, **snap_doc})

    def execute(self):
        sweep = self.sweep()
        alerted = self.alert()
        self.claim_and_act()
        self.finish_snapshots()
        findings_key = self.record()
        summary = {
            "component": COMPONENT, "trigger": self.trigger, "run_id": self.run_id,
            "mode": self.s.mode, "safety_profile": self.s.safety_profile, "profile": self.s.profile,
            "sweep": sweep, "alerted": alerted, **self.counts, "errors": self.errors,
            "findings_lines": len(self.findings), "audit_records": len(self.audits),
            "findings_key": findings_key,
        }
        self.log.info("run_complete", **summary)
        if self.errors:
            raise RuntimeError(f"{self.errors} error(s) in this run; see approval_request_failed, "
                               "failure_alert_failed or state_write_lost_after_action")
        return summary


# -------------------------------------------------------- decision run ----

class DecisionRun(Run):
    """One Approve or Reject, already verified and consumed by the handler."""

    trigger = "approval-handler"
    file_prefix = "decision"

    def handle(self, token, decision):
        outcome = self._apply(token, decision)
        findings_key = self.record() if self.findings else None
        summary = {"component": COMPONENT, "trigger": self.trigger, "run_id": self.run_id,
                   "decision": decision, "token": _short(token), "outcome": outcome,
                   "mode": self.s.mode, **self.counts, "errors": self.errors,
                   "findings_key": findings_key}
        self.log.info("decision_complete", **summary)
        if self.errors:
            raise RuntimeError(f"{self.errors} error(s) in this decision run; see the log")
        return summary

    def _apply(self, token, decision):
        if decision not in DECISIONS:
            return "refused: unknown decision"
        req = self.approvals.get(token) if self.approvals else None
        if not req:
            return "refused: token not found"
        if not req.get("used"):
            return "refused: token not consumed by the approval handler"
        item = self.store.get(req["resource_arn"], req["waste_type"])
        if not item or item.get("status") != c.PENDING_APPROVAL or item.get("approval_token") != token:
            if item:
                self._touch(item, item.get("status"), item.get("status"), action="decision-ignored",
                            note=f"{decision}: record is no longer waiting on this token")
            return "refused: record no longer waiting on this token"

        guard = dict(extra_condition="#tok = :tok", extra_names={"#tok": "approval_token"},
                     extra_values={":tok": token})
        arn, waste = item["resource_arn"], item["waste_type"]
        if decision == "reject":
            until = self.now + self.s.reject_hold(waste)
            ok = self.store.transition(arn, waste, c.PENDING_APPROVAL, c.REJECTED, actor=REMEDIATOR,
                                       set_attrs={"rejected_until": iso(until)},
                                       remove_attrs=["approval_token", "approval_expires_at"], **guard)
            if ok:
                self._touch(item, c.PENDING_APPROVAL, c.REJECTED, action="rejected",
                            note=f"rejected by the approver; no new request before {iso(until)}")
            return "rejected" if ok else "refused: record changed"

        ok = self.store.transition(arn, waste, c.PENDING_APPROVAL, c.IN_PROGRESS, actor=REMEDIATOR,
                                   set_attrs={"claimed_at": iso(self.now)},
                                   remove_attrs=["approval_token", "approval_expires_at"], **guard)
        if not ok:
            return "refused: record changed"
        self.counts["claimed"] += 1
        self.recheck_and_continue(item, c.PENDING_APPROVAL)
        return "approved"


# -------------------------------------------------------------- handler ----

def handler(event, context):
    settings = load_settings()
    run_id = (getattr(context, "aws_request_id", None) or uuid.uuid4().hex)[:12]
    log = get_logger(COMPONENT).bind(run_id=run_id)
    store = StateStore(settings.state_table_name, log)
    event = event or {}
    if event.get("source") == "approval-handler":
        return DecisionRun(settings, store, log, Env(), run_id=run_id).handle(
            event.get("token"), event.get("decision"))
    return ScheduledRun(settings, store, log, Env(), run_id=run_id).execute()
