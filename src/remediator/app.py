"""finops-remediator (Plan 6.0_Final, Phase 3).

Two kinds of invocation:

Scheduled run ({"source": "schedule"}, or a manual invoke)
  1. Sweep.   Stale claims (15 minutes), ended rejections, and expired or
              token-less approvals go back to DETECTED. The token check is a
              GetItem on finops-approvals.
  2. Alert.   Every DETECTED record with no alerted_at is marked with a
              conditional write only one run can win; those records go into
              one digest email to finops-alerts, in every mode.
  3. Claim.   APPROVAL (Step 3.5b): each due record whose action needs approval
              moves to IN_PROGRESS with a conditional write.
  4. Re-check, then request. Live re-check: CLEAR -> RESOLVED, UNKNOWN ->
              DETECTED with no action, MATCH -> token into finops-approvals,
              approval email to finops-approvals, then one state write sets
              PENDING_APPROVAL, approval_token and approval_expires_at.
  5. Finish deletes.  Step 3.6.
  6. Record.  findings/ file (always) and one remediation-audit/ record per decision.

Decision run ({"source": "approval-handler", "token": ..., "decision": ...})
  Sent by finops-approval-handler after it has verified the HMAC and consumed
  the token. One resource only, no digest. Reject: PENDING_APPROVAL ->
  REJECTED with rejected_until. Approve: PENDING_APPROVAL -> IN_PROGRESS,
  live re-check, then the action (Step 3.6; until then the record returns to
  DETECTED with action-not-built).

Step 3.5b builds DRY_RUN and APPROVAL. ACTIVE, and every action itself (stop,
tag, snapshot, delete, release), arrive in Step 3.6: until then nothing here
can change a resource.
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

try:                                    # package import in the unit tests
    from . import recheck as live
except ImportError:                     # flat module in the Lambda package
    import recheck as live

COMPONENT = "remediator"
ACTOR = "finops-remediator"
SUBJECT_MAX = 100          # SNS email subject limit
BUILT_MODES = (c.MODE_DRY_RUN, c.MODE_APPROVAL)
DECISIONS = ("approve", "reject")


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
        self.counts = {"claimed": 0, "requested": 0, "resolved": 0, "unknown": 0,
                       "held": 0, "not_built": 0, "acted": 0}

    # ----- signing key -----
    def key(self):
        if self._key is None:
            self._key = tokens.load_key(self.env.signing_key_secret_arn)
        return self._key

    # ----- after a claim: live re-check, then request (or act from 3.6) -----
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
        # An approved action, or an automatic one: the actions arrive in Step 3.6.
        self._finish(item, c.DETECTED, "action-not-built", rc, status_before, plan=plan,
                     note="actions are built in Step 3.6; nothing was changed")
        self.counts["not_built"] += 1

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
        self.sns.publish(TopicArn=self.env.approvals_topic_arn, Subject=subject[:SUBJECT_MAX],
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
    def _touch(self, item, before, after, action, plan=None, rc=None, note=""):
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
            # Saving counts only once an action has removed the waste (R13).
            "est_monthly_saving_usd": 0.0,
        }
        self.findings.append(line)
        self.audits.append({
            **{k: line[k] for k in ("resource_arn", "waste_type", "region", "mode", "safety_profile",
                                    "action", "planned_action", "gate", "timestamp", "run_id")},
            "actor": ACTOR,
            "trigger": self.trigger,
            "profile": self.s.profile,
            "live_recheck": rc.as_audit() if rc else None,
            "before": {"status": before},
            "after": {"status": after},
            "snapshot_id": None,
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
                follow = f"{plan.action} (alert only)"
            else:
                follow = f"{plan.action} via {plan.gate}"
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
        self.sns.publish(TopicArn=self.env.alerts_topic_arn, Subject=subject[:SUBJECT_MAX],
                         Message="\n".join(lines))
        self.log.info("digest_sent", findings=len(won), est_monthly_cost_usd=round(total, 4))

    # ----- steps 3 and 4 -----
    def claim_and_request(self):
        if self.s.mode == c.MODE_DRY_RUN:
            return
        if self.s.mode not in BUILT_MODES:
            self.log.warning("mode_not_built", mode=self.s.mode,
                             detail="ACTIVE is added in Step 3.6; nothing claimed or acted on")
            return
        skipped_auto = 0
        for item in self.store.query_status(c.DETECTED):
            plan = plan_action(item, self.s)
            if plan.gate == c.GATE_AUTO:
                skipped_auto += 1          # tagging: Step 3.6
                continue
            if plan.gate != c.GATE_APPROVAL or not is_due(item, self.s, self.now, plan):
                continue
            if not self.store.claim(item, now=self.now):
                continue
            self.counts["claimed"] += 1
            self.recheck_and_continue(item, c.DETECTED)
        if skipped_auto:
            self.log.info("auto_actions_not_built", findings=skipped_auto,
                          detail="tagging runs from Step 3.6")

    def execute(self):
        sweep = self.sweep()
        alerted = self.alert()
        self.claim_and_request()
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
            raise RuntimeError(f"{self.errors} approval request(s) failed; see approval_request_failed")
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
                   "mode": self.s.mode, **self.counts, "findings_key": findings_key}
        self.log.info("decision_complete", **summary)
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
