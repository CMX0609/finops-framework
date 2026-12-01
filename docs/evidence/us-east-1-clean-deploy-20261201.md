# Step 4.6b: us-east-1 clean-deploy test (2026-12-01, 18:16-19:04 MYT)

Design document 14.6 (Step 4.6 design). M4 bullets 3 and 4.

## Baseline (account-wide items, before anything was created)

| Item | Command | Count |
| --- | --- | --- |
| CloudTrail trails | `aws cloudtrail describe-trails --region ap-southeast-1 --query "length(trailList)"` | 1 |
| Budgets | `aws budgets describe-budgets --account-id 048792022733 --query "length(Budgets)"` | 1 |
| Anomaly subscriptions | `aws ce get-anomaly-subscriptions` | 2: finops-anomaly-sub (IMMEDIATE, 1.0) and Default-Services-Subscription (DAILY, AWS's own, created with the default monitor) |
| Anomaly monitors | `aws ce get-anomaly-monitors --query "length(AnomalyMonitors)"` | 1 |
| CloudFront distributions | `aws cloudfront list-distributions --query "length(DistributionList.Items)"` | 1 (finops-dashboard). The first try with DistributionList.Quantity printed null: the CLI merges pages and drops Quantity |
| Config recorders in us-east-1 | `aws configservice describe-configuration-recorders --region us-east-1` | 0 |

## Deploy

1. Something to find: `aws cloudformation deploy --region us-east-1 --stack-name finops-scenarios --template-file scenarios/template.yaml --parameter-overrides ScenarioSet=S6_ONLY` -> S6 vol-050ece7d883a72798.
2. `DEPLOY_CONFIRM=true ./deploy.sh --test-region` ("TEST DEPLOYMENT in us-east-1"):
   - finops-foundation, change set 6e88e87f-f6fb-4c6b-baa7-fe8c286519c0, "Deployment s3 bucket: None" (no SAM bucket needed): exactly 11 Adds (AlertsTopic, AlertsEmailSubscription, ApprovalsTopic, ApprovalsEmailSubscription, AnomalyRawTopic, AnomalyRawTopicPolicy, ApprovalSigningKey, AuditBucket, AuditBucketPolicy, ReportsBucket, ResourceStateTable). No trail, budget, monitor, anomaly subscription, Config, dashboard or Slack secret. CREATE_COMPLETE 18:23:50 MYT. DashboardUrl output "none".
   - finops-framework, change set 1276f62f-e92d-42b1-9026-8ec3647755fe, deployment bucket finops-reports-048792022733-us-east-1, code and template uploaded under sam-artifacts/: every row an Add, no SlackNotifier resources (all 41 template resources plus SAM's layer, function URL, permissions, SNS subscription and EventInvokeConfigs). CREATE_COMPLETE 18:25:46 MYT start. Outputs: ModeDeployed DRY_RUN, ProfileDeployed TEST, SafetyProfileDeployed LAB, CommonLayerArn arn:aws:lambda:us-east-1:048792022733:layer:finops-common:1, ApprovalUrl https://zns3g3xjpjsmjwpjicu7ufgwgi0nadyr.lambda-url.us-east-1.on.aws/.
   - deploy.sh: "No dashboard distribution (CreateDashboard=false): dashboard page not uploaded"; one subscription awaiting confirmation on each topic.
3. Subscriptions confirmed with `aws sns confirm-subscription --authenticate-on-unsubscribe true` and the tokens from the two emails (screenshots us-east-1-alerts-confirmation-20261201.png, us-east-1-approvals-confirmation-20261201.png, both 18:23 MYT): get-subscription-attributes ConfirmationWasAuthenticated: finops-alerts true, finops-approvals true. This is the one manual step R10 allows.

## Test framework run by hand (DRY_RUN)

| Function | Result |
| --- | --- |
| finops-scanner-ec2 | regions_clean ["us-east-1"], regions_failed {}, evaluated 0, errors 0 |
| finops-scanner-ebs | regions_clean ["us-east-1"], evaluated 1, MATCH 1, created:DETECTED 1 (S6), errors 0 |
| finops-scanner-eip | regions_clean ["us-east-1"], route53_checked true, evaluated 0, errors 0 |
| finops-scanner-rds | regions_clean ["us-east-1"], evaluated 0, errors 0 |
| finops-scanner-tags | regions_clean ["us-east-1"], evaluated 1, CLEAR 1 (S6 carries CostCenter), errors 0 |
| finops-remediator `{"source":"schedule"}` | run 2750a667-bf9, mode DRY_RUN: alerted 1, claimed 0, requested 0, acted 0, errors 0, findings_lines 1, audit_records 1, findings/year=2026/month=12/day=01/run-20261201T103232Z-2750a667-bf9.jsonl |
| Digest email | "[finops] 1 new finding - DRY_RUN (LAB)" from arn:aws:sns:us-east-1:048792022733:finops-alerts, 18:32 MYT: vol-050ece7d883a72798 [ebs-unattached] us-east-1, USD 0.08, "would snapshot-and-delete (no action in DRY_RUN)" (us-east-1-dry-run-digest-20261201.png) |

## Checks while deployed

| Check | Result |
| --- | --- |
| Test state table (scan) | One item: arn:aws:ec2:us-east-1:048792022733:volume/vol-050ece7d883a72798, ebs-unattached, DETECTED, region us-east-1, alerted_at 2026-12-01T10:32:32Z. Nothing recorded outside us-east-1 |
| S6 | State available, 0 snapshots: DRY_RUN took no action (R1) |
| findings/ in the test reports bucket | one file, 506 bytes |
| Account-wide items, after | trails 1, budgets 1, anomaly subscriptions 2 (same two), monitors 1, distributions 1, Config recorders in us-east-1 0: identical to the baseline, so no account-wide duplicate was created |

M4 bullet 3 met: "The us-east-1 clean-deploy test succeeds in DRY_RUN, creates no account-wide duplicates, and records nothing outside us-east-1".

## Teardown

| Run | Result |
| --- | --- |
| 1st `./teardown-test-region.sh us-east-1` | Deleted finops-framework, then finops-foundation; stopped at the first bucket: `Unable to load paramfile file:///tmp/tmp.HvXMJtiDxD`. The AWS CLI on Windows is a native program and cannot open Git Bash's /tmp inside a file:// argument. Fixed: the delete batch is a file in the repository folder passed with a relative file:// path, as deploy.sh does for its templates (/*.json is git-ignored; removed on exit) |
| `./teardown-scenarios.sh` | finops-scenarios deleted in us-east-1 (none in ap-southeast-1), no finops-test=true snapshots, final check clean |
| 2nd run | Stacks not present; finops-audit-048792022733-us-east-1: 1 object version deleted, bucket deleted; finops-reports-048792022733-us-east-1: 13 object versions deleted, bucket deleted; finops-resource-state deleted; finops/approval-signing-key deleted with no recovery window; finops/slack-webhook not present. Sweep: every line 0 except log groups "?" (the listing failed). Cause: Git Bash rewrote the argument /aws/lambda/finops- into a Windows path. Fix: the script exports MSYS_NO_PATHCONV=1 (nothing in it is a local path). An independent `MSYS_NO_PATHCONV=1 aws logs describe-log-groups --log-group-name-prefix /aws/lambda/finops-` printed nothing: no log groups were left |
| 3rd run | Ran the previous copy: the first transfer of the fix to the laptop delivered the old file; re-sent and checked by SHA-256 (29c4a424...) |
| 4th run (19:04 MYT) | Everything "not present". Sweep: CloudFormation stacks, Lambda functions, Lambda layers, DynamoDB tables, S3 buckets finops-*-us-east-1, secrets finops/*, SNS topics, log groups /aws/lambda/finops-*, CloudWatch alarms, scheduler schedules: all 0. "Nothing finops left in us-east-1" |

M4 bullet 4 met: "After teardown-test-region.sh, no finops resources, stacks, buckets, tables or secrets remain in us-east-1 apart from scenario resources" (the scenario stack was removed too).

The home framework did not see S6: it was created after the 18:15 remediator run and deleted before the 19:00 scan.
