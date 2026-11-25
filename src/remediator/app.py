"""finops-remediator: the scheduled run of Plan 6.0_Final, Phase 3.

Step 3.4 builds DRY_RUN. A scheduled run does, in order:

1. Sweep.   StateStore.sweep(): stale claims (15 minutes), ended rejections and
            expired or token-less approvals go back to DETECTED.
2. Alert.   Every DETECTED record with no alerted_at is marked with a
            conditional write that only one run can win. The records this run
            won go into one digest email to finops-alerts, in every mode.
3. Claim.   } APPROVAL and ACTIVE only: built in Steps 3.5 and 3.6. Until
4. Act.     } then a non-DRY_RUN mode logs mode_not_built and acts on nothing,
5. Finish.  } so a half-built path can never touch a resource.
6. Record.  One JSON Lines file per run under findings/ in the reports bucket
            (always, even with no lines), and one JSON audit record per
            decision under remediation-audit/ in the audit bucket (R9).

The remediator never creates state records (no PutItem on the table) and
never acts in DRY_RUN (R1).
"""
import json
import os
import uuid

import boto3

from finops_common import constants as c
from finops_common import prices
from finops_common.log import get_logger
from finops_common.plans import needs_alert, plan_action
from finops_common.settings import load_settings
from finops_common.state import REMEDIATOR, StateStore, iso, utc_now

COMPONENT = "remediator"
ACTOR = "finops-remediator"
SUBJECT_MAX = 100          # SNS email subject limit
BUILT_MODES = (c.MODE_DRY_RUN,)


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


class Env:
    """Resource names from the function's environment (template.yaml)."""

    def __init__(self, env=None):
        env = os.environ if env is None else env
        self.alerts_topic_arn = env["ALERTS_TOPIC_ARN"]
        self.audit_bucket = env["AUDIT_BUCKET"]
        self.reports_bucket = env["REPORTS_BUCKET"]


# ------------------------------------------------------------- the run ----

class ScheduledRun:
    def __init__(self, settings, store, log, env, sns=None, s3=None, now=None, run_id=None):
        self.s = settings
        self.store = store
        self.log = log
        self.env = env
        self.sns = sns or boto3.client("sns")
        self.s3 = s3 or boto3.client("s3")
        self.now = now or utc_now()
        self.run_id = run_id or uuid.uuid4().hex[:12]
        self.findings = []     # lines for the findings/ file
        self.audits = []       # audit records for remediation-audit/

    # ----- step 1 -----
    def sweep(self):
        before = {s: {self._key(i): i for i in self.store.query_status(s)}
                  for s in (c.IN_PROGRESS, c.REJECTED, c.PENDING_APPROVAL)}
        # Step 3.5 passes token_exists (GetItem on finops-approvals).
        counts = self.store.sweep(now=self.now, lease=self.s.claim_lease, token_exists=None)
        if sum(v for k, v in counts.items() if k != "skipped"):
            for status, items in before.items():
                for key, item in items.items():
                    after = self.store.get(*key)
                    if after and after.get("status") == c.DETECTED:
                        self._touch(item, status, c.DETECTED, action="sweep-reset",
                                    note=f"sweep returned {status} to DETECTED")
        return counts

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
            self._touch(item, c.DETECTED, c.DETECTED, action=c.ACTION_ALERT_ONLY,
                        planned_action=plan.action, gate=plan.gate, note=plan.reason)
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
            follow = (f"would {plan.action} (no action in DRY_RUN)" if self.s.mode == c.MODE_DRY_RUN
                      else f"{plan.action} via {plan.gate}")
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

    # ----- step 6 -----
    def record(self):
        findings_key = f"{date_prefix('findings', self.now)}run-{self.now:%Y%m%dT%H%M%SZ}-{self.run_id}.jsonl"
        body = "".join(_json(line) + "\n" for line in self.findings)
        self.s3.put_object(Bucket=self.env.reports_bucket, Key=findings_key,
                           Body=body.encode(), ContentType="application/x-ndjson")
        for i, audit in enumerate(self.audits):
            key = (f"{date_prefix('remediation-audit', self.now)}{self.now:%Y%m%dT%H%M%SZ}-"
                   f"{self.run_id}-{i:03d}-{resource_id(audit['resource_arn'])}-{audit['waste_type']}.json")
            self.s3.put_object(Bucket=self.env.audit_bucket, Key=key,
                               Body=_json(audit).encode(), ContentType="application/json")
        return findings_key

    # ----- bookkeeping -----
    @staticmethod
    def _key(item):
        return item["resource_arn"], item["waste_type"]

    def _touch(self, item, before, after, action, planned_action=None, gate=None, note=""):
        cost = monthly_cost(item)
        line = {
            "run_id": self.run_id, "timestamp": iso(self.now),
            "resource_arn": item["resource_arn"], "resource_id": resource_id(item["resource_arn"]),
            "waste_type": item["waste_type"], "region": item.get("region"),
            "status_before": before, "status_after": after,
            "action": action, "planned_action": planned_action, "gate": gate,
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
            "trigger": "schedule",
            "profile": self.s.profile,
            "live_recheck": None,          # no re-check: nothing is acted on in this step
            "before": {"status": before},
            "after": {"status": after},
            "snapshot_id": None,
            "note": note,
        })

    def execute(self):
        counts = self.sweep()
        alerted = self.alert()
        if self.s.mode not in BUILT_MODES:
            self.log.warning("mode_not_built", mode=self.s.mode,
                             detail="claim and act are added in Steps 3.5 and 3.6; nothing acted on")
        findings_key = self.record()
        summary = {
            "component": COMPONENT, "run_id": self.run_id, "mode": self.s.mode,
            "safety_profile": self.s.safety_profile, "profile": self.s.profile,
            "sweep": counts, "alerted": alerted, "claimed": 0, "acted": 0,
            "findings_lines": len(self.findings), "audit_records": len(self.audits),
            "findings_key": findings_key,
        }
        self.log.info("run_complete", **summary)
        return summary


def handler(event, context):
    settings = load_settings()
    run_id = (getattr(context, "aws_request_id", None) or uuid.uuid4().hex)[:12]
    log = get_logger(COMPONENT).bind(run_id=run_id)
    if (event or {}).get("source") == "approval-handler":
        # Step 3.5. Refuse rather than guess.
        log.error("approval_path_not_built", event_keys=sorted(event))
        raise RuntimeError("approval decisions are handled from Step 3.5")
    store = StateStore(settings.state_table_name, log)
    return ScheduledRun(settings, store, log, Env(), run_id=run_id).execute()
