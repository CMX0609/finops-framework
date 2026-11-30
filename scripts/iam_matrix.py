#!/usr/bin/env python3
"""
Least-privilege matrix for the finops-framework IAM roles (Plan 6.0_Final, M1;
extended in Step 3.6g with SchedulerRole and the approval handler's function-URL
era cases, closing open issue 13; Step 3.8: the Slack notifier is checked on the
real finops/slack-webhook ARN from the foundation export, plus a look-alike
secret with another suffix that must be denied; Step 4.3: the reporter's reads
of anomalies/ and costs/estate/, and SchedulerRole invoking finops-reporter).

Runs every role through the IAM policy simulator (SimulatePrincipalPolicy,
the API behind `aws iam simulate-principal-policy`) with a list of calls that
must be allowed and a list that must be denied. The simulator doesn't read
real tags, so tag cases pass aws:ResourceTag/... as context entries.

Live AWS calls (read-only: CloudFormation DescribeStacks and IAM
SimulatePrincipalPolicy). Not a pytest test, so it lives in scripts/.

Needs finops-foundation and finops-framework deployed with EnableSlack=true
(samconfig.toml from Step 3.8), so SlackNotifierRole and the export exist.

Usage (repo root, AWS_PROFILE=finops):
    python scripts/iam_matrix.py --expect-profile LAB
    python scripts/iam_matrix.py --expect-profile PRODUCTION

Writes docs/evidence/iam-matrix-<PROFILE>-<timestamp>.md and .csv.
Exit code 0 only if every case passes and none are skipped.
"""
import argparse
import csv
import datetime as dt
import sys
from pathlib import Path

import boto3
from botocore.config import Config

ALLOW = "allowed"
DENY = "denied"  # passes on implicitDeny or explicitDeny
PROFILES = ("LAB", "PRODUCTION")

EXCL = (("aws:ResourceTag/finops-exclude", "true"),)
TEST = (("aws:ResourceTag/finops-test", "true"),)
EXCL_TEST = EXCL + TEST

ROLE_KEYS = {
    "ScannerEc2": "ScannerEc2RoleArn",
    "ScannerEbs": "ScannerEbsRoleArn",
    "ScannerEip": "ScannerEipRoleArn",
    "ScannerRds": "ScannerRdsRoleArn",
    "ScannerTags": "ScannerTagsRoleArn",
    "Remediator": "RemediatorRoleArn",
    "ApprovalHandler": "ApprovalHandlerRoleArn",
    "AnomalyProcessor": "AnomalyProcessorRoleArn",
    "Reporter": "ReporterRoleArn",
    "SlackNotifier": "SlackNotifierRoleArn",
    "Scheduler": "SchedulerRoleArn",
}

LOG_GROUPS = {
    "ScannerEc2": "finops-scanner-ec2",
    "ScannerEbs": "finops-scanner-ebs",
    "ScannerEip": "finops-scanner-eip",
    "ScannerRds": "finops-scanner-rds",
    "ScannerTags": "finops-scanner-tags",
    "Remediator": "finops-remediator",
    "ApprovalHandler": "finops-approval-handler",
    "AnomalyProcessor": "finops-anomaly-processor",
    "Reporter": "finops-reporter",
    "SlackNotifier": "finops-slack-notifier",
}


def stack_outputs(cf, name):
    stack = cf.describe_stacks(StackName=name)["Stacks"][0]
    return {o["OutputKey"]: o["OutputValue"] for o in stack.get("Outputs", [])}


def build_cases(acct, region, fnd):
    """Return a list of (role, action, resource, context, expected).

    expected is ALLOW / DENY, or a dict keyed by SafetyProfile.
    """
    r = region
    inst = f"arn:aws:ec2:{r}:{acct}:instance/i-0123456789abcdef0"
    vol = f"arn:aws:ec2:{r}:{acct}:volume/vol-0123456789abcdef0"
    vol_use1 = f"arn:aws:ec2:us-east-1:{acct}:volume/vol-0fedcba9876543210"
    eip = f"arn:aws:ec2:{r}:{acct}:elastic-ip/eipalloc-0123456789abcdef0"
    snap = f"arn:aws:ec2:{r}::snapshot/snap-0123456789abcdef0"
    db = f"arn:aws:rds:{r}:{acct}:db:finops-test-db"
    dbsnap = f"arn:aws:rds:{r}:{acct}:snapshot:finops-test-db-final"
    state = f"arn:aws:dynamodb:{r}:{acct}:table/finops-resource-state"
    index = f"{state}/index/status-index"
    approvals_t = f"arn:aws:dynamodb:{r}:{acct}:table/finops-approvals"
    other_t = f"arn:aws:dynamodb:{r}:{acct}:table/not-a-finops-table"
    audit = f"arn:aws:s3:::{fnd['AuditBucketName']}"
    reports = f"arn:aws:s3:::finops-reports-{acct}-{r}"
    alerts = fnd["AlertsTopicArn"]
    approvals_topic = f"arn:aws:sns:{r}:{acct}:finops-approvals"
    signing = fnd["SigningKeySecretArn"]
    # The real ARN (Step 3.8, D4 closed for Slack). The look-alike has the same
    # name and another 6-character suffix: an exact-ARN policy must deny it.
    slack = fnd["SlackWebhookSecretArn"]
    slack_lookalike = slack[:-6] + ("zzzzzz" if not slack.endswith("zzzzzz") else "yyyyyy")
    remediator_fn = f"arn:aws:lambda:{r}:{acct}:function:finops-remediator"
    handler_fn = f"arn:aws:lambda:{r}:{acct}:function:finops-approval-handler"
    scheduled_fns = [f"arn:aws:lambda:{r}:{acct}:function:{n}" for n in (
        "finops-scanner-ec2", "finops-scanner-ebs", "finops-scanner-eip",
        "finops-scanner-rds", "finops-scanner-tags", "finops-remediator", "finops-reporter")]
    other_fn = f"arn:aws:lambda:{r}:{acct}:function:not-a-finops-function"
    rule = f"arn:aws:config:{r}:{acct}:config-rule/config-rule-abc123"
    zone = "arn:aws:route53:::hostedzone/Z0123456789ABCDEFGHIJ"

    def log(role):
        return (f"arn:aws:logs:{r}:{acct}:log-group:/aws/lambda/"
                f"{LOG_GROUPS[role]}:log-stream:2026/11/22/[$LATEST]0123abcd")

    cases = []

    def add(role, action, resource, expected, ctx=()):
        cases.append((role, action, resource, ctx, expected))

    def own_logs(role):
        add(role, "logs:CreateLogStream", log(role), ALLOW)
        add(role, "logs:PutLogEvents", log(role), ALLOW)
        add(role, "logs:CreateLogGroup", log(role), DENY)
        other = "Remediator" if role != "Remediator" else "ScannerEc2"
        add(role, "logs:PutLogEvents", log(other), DENY)

    def no_resource_writes(role):
        """Plan matrix: no ec2 or rds write action."""
        add(role, "ec2:StopInstances", inst, DENY)
        add(role, "ec2:TerminateInstances", inst, DENY)
        add(role, "ec2:DeleteVolume", vol, DENY, TEST)
        add(role, "ec2:ReleaseAddress", eip, DENY, TEST)
        add(role, "ec2:CreateTags", inst, DENY)
        add(role, "ec2:CreateSnapshot", vol, DENY)
        add(role, "rds:StopDBInstance", db, DENY)
        add(role, "rds:DeleteDBInstance", db, DENY, TEST)
        add(role, "rds:AddTagsToResource", db, DENY)

    # ---------------- Scanners ----------------
    scanners = ["ScannerEc2", "ScannerEbs", "ScannerEip", "ScannerRds", "ScannerTags"]
    for s in scanners:
        no_resource_writes(s)
        add(s, "ec2:DescribeRegions", "*", ALLOW)
        # Own state records only
        add(s, "dynamodb:GetItem", state, ALLOW)
        add(s, "dynamodb:PutItem", state, ALLOW)
        add(s, "dynamodb:UpdateItem", state, ALLOW)
        add(s, "dynamodb:Query", index, ALLOW)
        add(s, "dynamodb:DeleteItem", state, DENY)
        add(s, "dynamodb:PutItem", other_t, DENY)
        add(s, "dynamodb:UpdateItem", other_t, DENY)
        add(s, "dynamodb:PutItem", approvals_t, DENY)
        add(s, "s3:PutObject", f"{audit}/remediation-audit/x.json", DENY)
        add(s, "sns:Publish", alerts, DENY)
        add(s, "secretsmanager:GetSecretValue", signing, DENY)
        own_logs(s)

    add("ScannerEc2", "ec2:DescribeInstances", "*", ALLOW)
    add("ScannerEc2", "ec2:DescribeInstanceTypes", "*", ALLOW)
    add("ScannerEc2", "cloudwatch:GetMetricData", "*", ALLOW)
    add("ScannerEc2", "config:GetComplianceDetailsByConfigRule", rule, DENY)

    add("ScannerEbs", "ec2:DescribeVolumes", "*", ALLOW)
    add("ScannerEbs", "config:GetComplianceDetailsByConfigRule", rule, ALLOW)
    add("ScannerEbs", "cloudwatch:GetMetricData", "*", DENY)

    add("ScannerEip", "ec2:DescribeAddresses", "*", ALLOW)
    add("ScannerEip", "route53:ListHostedZones", "*", ALLOW)
    add("ScannerEip", "route53:ListResourceRecordSets", zone, ALLOW)
    add("ScannerEip", "route53:ChangeResourceRecordSets", zone, DENY)
    add("ScannerEip", "cloudwatch:GetMetricData", "*", DENY)

    add("ScannerRds", "rds:DescribeDBInstances", "*", ALLOW)
    add("ScannerRds", "cloudwatch:GetMetricData", "*", ALLOW)

    add("ScannerTags", "ec2:DescribeInstances", "*", ALLOW)
    add("ScannerTags", "ec2:DescribeVolumes", "*", ALLOW)
    add("ScannerTags", "ec2:DescribeAddresses", "*", ALLOW)
    add("ScannerTags", "rds:DescribeDBInstances", "*", ALLOW)
    add("ScannerTags", "cloudwatch:GetMetricData", "*", DENY)

    # ---------------- Remediator ----------------
    m = "Remediator"
    # Non-destructive writes, every profile
    add(m, "ec2:StopInstances", inst, ALLOW)
    add(m, "ec2:CreateSnapshot", vol, ALLOW)
    add(m, "ec2:CreateTags", inst, ALLOW)
    add(m, "ec2:CreateTags", vol, ALLOW)
    add(m, "ec2:CreateTags", eip, ALLOW)
    add(m, "ec2:CreateTags", snap, ALLOW)
    add(m, "rds:StopDBInstance", db, ALLOW)
    add(m, "rds:CreateDBSnapshot", dbsnap, ALLOW)
    add(m, "rds:AddTagsToResource", db, ALLOW)
    # Step 3.6: CreateSnapshot also authorizes the new snapshot; DeleteDBInstance
    # with a final snapshot needs rds:CreateDBSnapshot on the db and
    # rds:AddTagsToResource on the snapshot (CopyTagsToSnapshot)
    add(m, "ec2:CreateSnapshot", snap, ALLOW)
    add(m, "rds:CreateDBSnapshot", db, ALLOW)
    add(m, "rds:AddTagsToResource", dbsnap, ALLOW)
    add(m, "dynamodb:UpdateItem", approvals_t, DENY)
    add(m, "dynamodb:DeleteItem", approvals_t, DENY)
    add(m, "lambda:InvokeFunction", remediator_fn, DENY)
    # Never: terminate
    add(m, "ec2:TerminateInstances", inst, DENY)
    add(m, "ec2:TerminateInstances", inst, DENY, TEST)
    # Never: any write on finops-exclude=true
    add(m, "ec2:StopInstances", inst, DENY, EXCL)
    add(m, "ec2:CreateSnapshot", vol, DENY, EXCL)
    add(m, "ec2:CreateTags", inst, DENY, EXCL)
    add(m, "rds:StopDBInstance", db, DENY, EXCL)
    add(m, "rds:AddTagsToResource", db, DENY, EXCL)
    add(m, "ec2:DeleteVolume", vol, DENY, EXCL_TEST)
    add(m, "ec2:ReleaseAddress", eip, DENY, EXCL_TEST)
    add(m, "rds:DeleteDBInstance", db, DENY, EXCL_TEST)
    # Destructive actions by SafetyProfile
    lab_only = {"LAB": ALLOW, "PRODUCTION": DENY}
    add(m, "ec2:DeleteVolume", vol, lab_only, TEST)
    add(m, "ec2:DeleteVolume", vol_use1, lab_only, TEST)  # cross-region (S6)
    add(m, "ec2:ReleaseAddress", eip, lab_only, TEST)
    add(m, "rds:DeleteDBInstance", db, lab_only, TEST)
    add(m, "ec2:DeleteVolume", vol, DENY)        # no finops-test tag
    add(m, "ec2:ReleaseAddress", eip, DENY)
    add(m, "rds:DeleteDBInstance", db, DENY)
    # Live re-check
    for a in ["ec2:DescribeInstances", "ec2:DescribeInstanceTypes", "ec2:DescribeVolumes",
              "ec2:DescribeSnapshots", "ec2:DescribeAddresses", "rds:DescribeDBInstances",
              "rds:DescribeDBSnapshots", "cloudwatch:GetMetricData", "route53:ListHostedZones"]:
        add(m, a, "*", ALLOW)
    add(m, "route53:ListResourceRecordSets", zone, ALLOW)
    # Framework data
    add(m, "dynamodb:GetItem", state, ALLOW)
    add(m, "dynamodb:UpdateItem", state, ALLOW)
    add(m, "dynamodb:Query", index, ALLOW)
    add(m, "dynamodb:PutItem", state, DENY)
    add(m, "dynamodb:DeleteItem", state, DENY)
    add(m, "dynamodb:GetItem", approvals_t, ALLOW)
    add(m, "dynamodb:PutItem", approvals_t, ALLOW)
    add(m, "s3:PutObject", f"{audit}/remediation-audit/2026/11/22/x.json", ALLOW)
    add(m, "s3:PutObject", f"{reports}/findings/year=2026/month=11/day=22/run.jsonl", ALLOW)
    add(m, "s3:PutObject", f"{audit}/cloudtrail/x.json", DENY)
    add(m, "s3:DeleteObject", f"{audit}/remediation-audit/2026/11/22/x.json", DENY)
    add(m, "sns:Publish", alerts, ALLOW)
    add(m, "sns:Publish", approvals_topic, ALLOW)
    add(m, "secretsmanager:GetSecretValue", signing, ALLOW)
    add(m, "secretsmanager:GetSecretValue", slack, DENY)
    own_logs(m)

    # ---------------- Approval handler ----------------
    h = "ApprovalHandler"
    no_resource_writes(h)
    add(h, "ec2:DescribeInstances", "*", DENY)
    add(h, "rds:DescribeDBInstances", "*", DENY)
    add(h, "dynamodb:GetItem", approvals_t, ALLOW)
    add(h, "dynamodb:UpdateItem", approvals_t, ALLOW)
    add(h, "dynamodb:PutItem", approvals_t, DENY)
    add(h, "dynamodb:DeleteItem", approvals_t, DENY)
    add(h, "dynamodb:PutItem", state, DENY)
    add(h, "dynamodb:UpdateItem", state, DENY)
    add(h, "secretsmanager:GetSecretValue", signing, ALLOW)
    add(h, "secretsmanager:GetSecretValue", slack, DENY)
    add(h, "lambda:InvokeFunction", remediator_fn, ALLOW)
    add(h, "lambda:InvokeFunction", other_fn, DENY)
    add(h, "sns:Publish", alerts, DENY)
    # Function-URL era (Step 3.5b): the handler never reads or writes the state
    # table, never calls itself or a URL, and writes no S3 records
    add(h, "dynamodb:GetItem", state, DENY)
    add(h, "dynamodb:Query", index, DENY)
    add(h, "lambda:InvokeFunction", handler_fn, DENY)
    add(h, "lambda:InvokeFunctionUrl", handler_fn, DENY)
    add(h, "lambda:InvokeFunctionUrl", remediator_fn, DENY)
    add(h, "s3:PutObject", f"{audit}/remediation-audit/x.json", DENY)
    add(h, "s3:PutObject", f"{reports}/findings/year=2026/month=11/day=22/run.jsonl", DENY)
    own_logs(h)

    # ---------------- Anomaly processor ----------------
    a = "AnomalyProcessor"
    no_resource_writes(a)
    add(a, "s3:PutObject", f"{reports}/anomalies/year=2026/month=11/day=22/a.json", ALLOW)
    add(a, "s3:PutObject", f"{reports}/findings/year=2026/month=11/day=22/run.jsonl", DENY)
    add(a, "sns:Publish", alerts, ALLOW)
    add(a, "dynamodb:UpdateItem", state, DENY)
    own_logs(a)

    # ---------------- Reporter ----------------
    p = "Reporter"
    no_resource_writes(p)
    add(p, "ce:GetCostAndUsage", "*", ALLOW)
    add(p, "dynamodb:Query", state, ALLOW)
    add(p, "dynamodb:Query", index, ALLOW)
    add(p, "dynamodb:UpdateItem", state, DENY)
    add(p, "dynamodb:PutItem", state, DENY)
    add(p, "s3:PutObject", f"{reports}/costs/2026-11-22.json", ALLOW)
    add(p, "s3:PutObject", f"{reports}/dashboard/data.json", ALLOW)
    add(p, "s3:PutObject", f"{reports}/findings/year=2026/month=11/day=22/run.jsonl", DENY)
    add(p, "sns:Publish", alerts, ALLOW)
    # Step 4.3 (design document 14.3): list and read anomalies/ and costs/estate/ only
    add(p, "s3:ListBucket", reports, ALLOW, (("s3:prefix", "anomalies/"),))
    add(p, "s3:ListBucket", reports, ALLOW, (("s3:prefix", "costs/estate/"),))
    add(p, "s3:ListBucket", reports, DENY, (("s3:prefix", "findings/"),))
    add(p, "s3:ListBucket", reports, DENY, (("s3:prefix", "costs/"),))
    add(p, "s3:GetObject", f"{reports}/anomalies/year=2026/month=11/day=27/anomaly-x.json", ALLOW)
    add(p, "s3:GetObject", f"{reports}/costs/estate/estate-20261201T000000Z.json", ALLOW)
    add(p, "s3:GetObject", f"{reports}/findings/year=2026/month=11/day=22/run.jsonl", DENY)
    add(p, "s3:GetObject", f"{reports}/costs/year=2026/month=12/day=07/ce-x.json", DENY)
    add(p, "s3:GetObject", f"{audit}/remediation-audit/x.json", DENY)
    add(p, "s3:DeleteObject", f"{reports}/dashboard/data.json", DENY)
    add(p, "lambda:InvokeFunction", remediator_fn, DENY)
    own_logs(p)

    # ---------------- Slack notifier ----------------
    n = "SlackNotifier"
    no_resource_writes(n)
    add(n, "secretsmanager:GetSecretValue", slack, ALLOW)
    add(n, "secretsmanager:GetSecretValue", slack_lookalike, DENY)
    add(n, "secretsmanager:GetSecretValue", signing, DENY)
    add(n, "sns:Publish", alerts, DENY)
    own_logs(n)

    # ---------------- Scheduler (EventBridge Scheduler execution role) ----------------
    # Invokes the five scanners and the remediator (Step 3.4) and the reporter (Step 4.3) only.
    # It has no log group of its own, so own_logs() does not apply.
    c = "Scheduler"
    for fn in scheduled_fns:
        add(c, "lambda:InvokeFunction", fn, ALLOW)
    add(c, "lambda:InvokeFunction", handler_fn, DENY)
    add(c, "lambda:InvokeFunction", other_fn, DENY)
    add(c, "lambda:InvokeFunctionUrl", handler_fn, DENY)
    no_resource_writes(c)
    add(c, "ec2:DescribeInstances", "*", DENY)
    add(c, "rds:DescribeDBInstances", "*", DENY)
    add(c, "dynamodb:GetItem", state, DENY)
    add(c, "dynamodb:PutItem", state, DENY)
    add(c, "dynamodb:UpdateItem", state, DENY)
    add(c, "dynamodb:PutItem", approvals_t, DENY)
    add(c, "s3:PutObject", f"{audit}/remediation-audit/x.json", DENY)
    add(c, "sns:Publish", alerts, DENY)
    add(c, "secretsmanager:GetSecretValue", signing, DENY)
    add(c, "logs:PutLogEvents", log("Remediator"), DENY)

    return cases


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[1])
    ap.add_argument("--expect-profile", required=True, choices=PROFILES,
                    help="SafetyProfile the framework stack must be deployed with")
    ap.add_argument("--framework-stack", default="finops-framework")
    ap.add_argument("--foundation-stack", default="finops-foundation")
    ap.add_argument("--region", default="ap-southeast-1")
    args = ap.parse_args()

    cfg = Config(region_name=args.region, retries={"max_attempts": 10, "mode": "standard"})
    cf = boto3.client("cloudformation", config=cfg)
    iam = boto3.client("iam", config=cfg)
    acct = boto3.client("sts", config=cfg).get_caller_identity()["Account"]

    fw = stack_outputs(cf, args.framework_stack)
    fnd = stack_outputs(cf, args.foundation_stack)

    if "SlackWebhookSecretArn" not in fnd:
        print(f"ERROR: {args.foundation_stack} has no SlackWebhookSecretArn output. "
              "Deploy it with EnableSlack=true first.", file=sys.stderr)
        return 2

    deployed = fw.get("SafetyProfileDeployed")
    if deployed != args.expect_profile:
        print(f"ERROR: {args.framework_stack} is deployed with SafetyProfile={deployed}, "
              f"expected {args.expect_profile}. Redeploy first.", file=sys.stderr)
        return 2

    profile = args.expect_profile
    cases = build_cases(acct, args.region, fnd)
    rows, passed, failed, skipped = [], 0, 0, 0

    for i, (role, action, resource, ctx, expected) in enumerate(cases, 1):
        exp = expected[profile] if isinstance(expected, dict) else expected
        ctx_txt = ", ".join(f"{k}={v}" for k, v in ctx) or "-"
        role_arn = fw.get(ROLE_KEYS[role])
        if not role_arn:
            rows.append([i, role, action, resource, ctx_txt, exp, "SKIPPED (role not deployed)", "SKIP"])
            skipped += 1
            continue
        kwargs = {"PolicySourceArn": role_arn, "ActionNames": [action], "ResourceArns": [resource]}
        if ctx:
            kwargs["ContextEntries"] = [
                {"ContextKeyName": k, "ContextKeyValues": [v], "ContextKeyType": "string"}
                for k, v in ctx
            ]
        res = iam.simulate_principal_policy(**kwargs)["EvaluationResults"][0]
        decision = res["EvalDecision"]
        ok = (decision == "allowed") if exp == ALLOW else (decision in ("implicitDeny", "explicitDeny"))
        missing = res.get("MissingContextValues") or []
        if missing:
            decision += f" (missing context: {', '.join(missing)})"
        rows.append([i, role, action, resource, ctx_txt, exp, decision, "PASS" if ok else "FAIL"])
        passed += ok
        failed += (not ok)

    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M")
    out_dir = Path("docs/evidence")
    out_dir.mkdir(parents=True, exist_ok=True)
    base = out_dir / f"iam-matrix-{profile}-{stamp}"
    header = ["#", "Role", "Action", "Resource", "Context", "Expected", "Decision", "Result"]

    with open(f"{base}.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)

    with open(f"{base}.md", "w", encoding="utf-8") as f:
        f.write(f"# Least-privilege matrix: SafetyProfile={profile}\n\n")
        f.write(f"Run {dt.datetime.now().isoformat(timespec='seconds')} against "
                f"{args.framework_stack} in account {acct}, {args.region}. "
                f"Tool: IAM SimulatePrincipalPolicy (boto3).\n\n")
        f.write(f"Result: {passed} passed, {failed} failed, {skipped} skipped, "
                f"{len(rows)} cases.\n\n")
        f.write("| " + " | ".join(header) + " |\n")
        f.write("| " + " | ".join("---" for _ in header) + " |\n")
        for row in rows:
            f.write("| " + " | ".join(str(c).replace("|", "\\|") for c in row) + " |\n")

    for row in rows:
        if row[-1] != "PASS":
            print(f"{row[-1]}: #{row[0]} {row[1]} {row[2]} on {row[3]} "
                  f"[{row[4]}] expected {row[5]}, got {row[6]}")
    print(f"\nSafetyProfile={profile}: {passed} passed, {failed} failed, "
          f"{skipped} skipped, {len(rows)} cases")
    print(f"Evidence: {base}.md and {base}.csv")
    return 0 if failed == 0 and skipped == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
