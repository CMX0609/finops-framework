# STATE.md — FinOps Framework FYP build

Last updated: 2026-11-23 11:45 MYT (**Phase 2 complete. Milestone M2 passed 2026-11-23 11:38 MYT.** End-of-phase update)
Build spec: FYP Development Plan 6.0_Final. Intent: Investigation Report (TP071180).
All values below come from console screens and command output pasted during the session, not from memory.

## Where we are

- **Phase:** 2 — State store and core scanners: **complete, M2 passed 2026-11-23** (planned W4 to W7, 23 Nov to 20 Dec 2026, so about four weeks ahead of schedule). Next: Phase 3 — Scheduling, alerting, remediation and the approval gate (planned W8 to W11, 21 Dec 2026 to 17 Jan 2027). Phase 1 complete, M1 passed 2026-11-22
- **Done:** account, root security, IAM Identity Center, billing access, Cost Explorer, anomaly monitor check, Compute Optimizer, Lambda quota request, local toolchain, CLI SSO profile, repository and venv, cost allocation tags (Step 1.13, 2026-11-22), framework IAM roles (Step 1.14), least-privilege simulator test (Step 1.15), design document (Step 1.16, docs/design-document.md), deploy.sh (Step 1.17), Pricing Calculator estimate (Step 1.18), M1 exit check (Step 1.19). Phase 2: Step 2.1 key decision (D7), finops-resource-state table and exports, framework roles import the state-table ARN (2026-11-23); Step 2.2 finops-common layer (prebuilt python/ layout, no sam build); Step 2.3 finops-scanner-ec2 deployed and smoke-tested (22 regions clean), OOM fixed by a shared boto3 Session; Step 2.4 finops-scanner-ebs, Step 2.5 finops-scanner-eip, Step 2.6 finops-scanner-rds, Step 2.7 finops-scanner-tags, each deployed with a live smoke test (2026-11-23)
- **Foundation:** Phase 1 resources deployed (parts 1-3, 2026-11-20). Phase 2 finops-resource-state added 2026-11-23 00:48 MYT
- **Framework:** Phase 1 IAM roles deployed (Step 1.14, 2026-11-22, SafetyProfile=LAB, EnableSlack=false). State-table ARNs switched to Fn::ImportValue 2026-11-23 00:55 MYT. finops-common layer (version 2) and all five scanners added 2026-11-23 (Profile=TEST). No schedules yet (Phase 3): scanners are invoked by hand
- **Phase 2 finished with:** Step 2.8 M2 live checks (2.8a-f), all 9 checks passed live, every test resource torn down, state table left with 0 DETECTED records
- **Not started:** Phase 3

## Exact next step

**Phase 3, Step 3.1:** settle the Phase 3 build order before writing code. The plan builds DRY_RUN first, then APPROVAL, then ACTIVE. Points to settle at the start:
(a) The reports bucket finops-reports-<account>-<region> is listed in the Phase 4 table (Foundation, Retain), but Phase 3 writers need it: the remediator writes findings/ and the anomaly processor writes anomalies/. It has to be created at the start of Phase 3. This is an ordering point within the plan, not a deviation.
(b) Foundation additions: the reports bucket, the finops-approvals SNS topic (approver email subscription, confirmed with --authenticate-on-unsubscribe true), and later finops/slack-webhook behind EnableSlack (W11), plus their exports (closes those D4 items).
(c) Framework additions: EventBridge Scheduler schedules (Asia/Kuala_Lumpur; TEST hourly at minute 0 for the scanners, minute 15 for the remediator), the scheduler execution role, finops-remediator (six-step run, 300 s), the finops-approvals table, finops-approval-handler with its function URL, finops-anomaly-processor, the two CloudWatch alarms, and the EbsGraceDays, EipGraceDays, RdsEscalateAfterStops, Mode and AllowAutoDestructive parameters. How TEST shortens the day-based grace periods has to be fixed here (settings.py note).
(d) Once schedules exist, scanners run hourly in TEST. That's cheap with no test resources, but every run writes logs.
Invoke scanners by hand with `--cli-read-timeout 150` (the CLI's default 60 s read timeout retries the invoke).
To re-run the matrix later: `sam deploy --config-env framework --parameter-overrides FoundationStackName=finops-foundation SafetyProfile=<LAB|PRODUCTION> EnableSlack=true Profile=TEST ScanRegions=ALL` (a command-line --parameter-overrides replaces samconfig's whole list, so repeat every non-default value), then `python scripts/iam_matrix.py --expect-profile <LAB|PRODUCTION>`, then `sam deploy --config-env framework` to restore the samconfig values.
Design document note: required-tags scope is EC2 instance, EBS volume and RDS instance, because REQUIRED_TAGS does not support AWS::EC2::EIP.

## Account

| Item | Value |
| --- | --- |
| Account ID | 048792022733 |
| Account name | chai-mingxuan-finops-fyp |
| Sign-up route | Sign up for AWS (advanced), Paid plan, Basic support |
| Root user email | chaimx94666@gmail.com |
| Root MFA | 2 devices: iPhone authenticator, Windows laptop key |
| Root access keys | None |
| Starting credit | USD 100 (checked 2026-11-09) |
| AWS Organizations | Organization ID o-tp4nhlzfxw. One account, this one is the management account (Deviation D1) |
| Home region | ap-southeast-1. Cost Explorer, Cost Anomaly Detection and Budgets APIs are called through us-east-1 |

## Identity and access

| Item | Value |
| --- | --- |
| IAM Identity Center | Organization instance, Single-Region, ap-southeast-1, AWS owned key. Multi-Region was not chosen because it needs a customer managed KMS key (about $1/month per key and per replica) and replicates to us-west-2, which the plan doesn't use |
| Access portal URL | https://d-966792d768.awsapps.com/start |
| MFA policy | Every sign-in (always-on). Users must register MFA at first sign-in |
| User | chai-admin (chaimx94666@gmail.com), MFA registered |
| Permission set | AdministratorAccess (predefined), session duration 4 hours, assigned to 048792022733 |
| Resulting IAM role | AWSReservedSSO_AdministratorAccess_46e0c01e6dfc98ad (created by Identity Center) |
| IAM user/role access to Billing | Activated by root on 2026-11-09 |
| Framework IAM roles | 9 roles created by finops-framework 2026-11-22, each trusting lambda.amazonaws.com only (checked on ScannerEc2Role with get-role). Stack tags Project, finops-managed, CostCenter propagated (list-role-tags). Names: finops-framework-ScannerEc2Role-qGF3aZnoGUzu, finops-framework-ScannerEbsRole-xctIdqYUKDb2, finops-framework-ScannerEipRole-3Z5VQwdUDGHI, finops-framework-ScannerRdsRole-bqrysVuid5x7, finops-framework-ScannerTagsRole-mggWyJwq2QWp, finops-framework-RemediatorRole-cV3DXt3qPZh3, finops-framework-ApprovalHandlerRole-OJ7rUd9mbbTc, finops-framework-AnomalyProcessorRole-eIvbbhrx2TD9, finops-framework-ReporterRole-JMiq1jtGTiam. ARNs are arn:aws:iam::048792022733:role/<name>. SlackNotifierRole not present (EnableSlack=false): it existed only for the Step 1.15 test as finops-framework-SlackNotifierRole-kMvgvZjA4owX, created 16:43 MYT and deleted by the 17:03 MYT redeploy |
| Service-linked roles | AWSServiceRoleForConfig (created 2026-11-20 by the failed part 3 deploy, kept by Retain, not managed by any stack; Deviation D3) |

## Billing and cost services

| Item | Status |
| --- | --- |
| Cost Explorer | Enabled 2026-11-09 about 21:27 MYT. Data viewable, showing $0.00 (checked 2026-11-20) |
| Cost allocation tags (Project, CostCenter) | Active. Activated in the console 2026-11-22 07:40:19 UTC (15:40 MYT); `aws ce list-cost-allocation-tags --tag-keys Project CostCenter --region us-east-1` shows Status Active for both. Backfill from 2026-11-01T00:00:00Z requested 07:42:38 UTC, SUCCEEDED 07:47:57 UTC (`list-cost-allocation-tag-backfill-history`). Cost Explorer refreshes once every 24 hours, so tag grouping may appear from 2026-11-23. Other user-defined keys listed and left Inactive on purpose (not in the plan): ManagedStackSource, Name, finops-managed, finops-test. Next backfill allowed no earlier than 2026-11-23 15:42 MYT |
| Anomaly monitor (existing, AWS-created) | Default-Services-Monitor, type DIMENSIONAL (AWS services, all services), managed by AWS, created 2026-11-09, arn:aws:ce::048792022733:anomalymonitor/9d0358a0-592b-4537-bbb5-cd3fe48f40e6. LastEvaluatedDate 2026-11-22T05:24:06Z (CLI). Console 2026-11-22: 0 anomalies MTD, total spend MTD $0.04, 2 alert subscriptions. The console shows no status field (D6) |
| Anomaly subscription (existing, AWS-created) | Default-Services-Subscription, email chaimx94666@gmail.com. Left unchanged |
| Compute Optimizer | Opted in, this account only, status Active. Enhanced infrastructure metrics off. Organizations trusted access not enabled, so the org-level account table shows "Cannot get accounts" (expected) |
| Lambda Concurrent executions (ap-southeast-1) | Increase approved, case closed. Applied value 1000 (reported 2026-11-20) |
| AWS Budget finops-dev-monthly | Created by finops-foundation 2026-11-20 (see Deployed resources). Recipient email verified 2026-11-22 (D5) |

## Local toolchain (Windows 11)

| Tool | Version |
| --- | --- |
| Python (venv, Lambda match) | 3.12.10 (3.11.4 kept as the system default) |
| AWS CLI | 2.39.5 |
| AWS SAM CLI | 1.171.0. Record this in the design document |
| Git | 2.50.1.windows.1 |
| Git Bash | GNU bash 5.2.37 (runs deploy.sh) |
| pytest | 9.2.0 |
| moto | 5.2.5 |
| boto3 | 1.43.126 |
| VS Code AWS Toolkit | Connected with profile:finops |

## CLI profile

| Item | Value |
| --- | --- |
| Profile | finops (SSO session finops-sso, start URL as above, SSO region ap-southeast-1) |
| Default region / output | ap-southeast-1 / json |
| Default profile | AWS_PROFILE=finops set with setx (user environment variable) |
| Identity check | aws sts get-caller-identity returns arn:aws:sts::048792022733:assumed-role/AWSReservedSSO_AdministratorAccess_46e0c01e6dfc98ad/chai-admin, in both PowerShell and Git Bash |
| Re-login | aws sso login |

## Repository

| Item | Value |
| --- | --- |
| Path | C:\Users\Maxcm\finops-framework |
| Branch / last commit | main / 3b8ab49 "Step 2.7: finops-scanner-tags with 13 tests; all five Phase 2 scanners deployed". Before it: b952b48 (Step 2.6 RDS), dce1683 (Step 2.5 EIP), Step 2.4 EBS + STATE commit, 793311b (Step 2.3), and on top 19baa01 (STATE after Steps 2.1-2.7), 069c1e9 (Step 2.2 layer), 277179b (STATE after 2.1), 7e2777a (Step 2.1c), 86b99ab (Step 2.1b, state table), 3e913de (design document D5, D6), c99fd57 (Step 1.18), 8c5cbb8 (STATE after 1.17), a0054a4 (Step 1.17), 4ecda98 (Step 1.16), 33abb8d (Step 1.15), ae7c2a6 (Step 1.14), d78cdeb (Step 1.13), ebd836f (Foundation part 3, D3) |
| Folders | src/ (scanner_ec2, scanner_ebs, scanner_eip, scanner_rds, scanner_tags, each app.py), scenarios/busy-load.sh (user data for the busy instance, LF; reused for S1n in Phase 4), layers/common/ (python/finops_common/: __init__, constants, log, settings, regions, prices, state), tests/ (conftest.py, test_common_*.py, test_scanner_ec2/ebs/eip/rds/tags.py: 164 tests; pytest.ini adds layers/common/python and src to the path), scenarios/ (empty), docs/ (design-document.md), docs/evidence/ (IAM matrix results, price snapshot), scripts/ (iam_matrix.py, price_snapshot.py; not in the plan's repo list, holds live-AWS scripts so tests/ stays pytest+moto only) |
| Tracked files | .gitignore, .gitattributes, requirements-dev.txt, STATE.md, foundation.yaml, samconfig.toml, template.yaml (ae7c2a6), scripts/iam_matrix.py and the four docs/evidence/iam-matrix-* files (33abb8d), docs/design-document.md, scripts/price_snapshot.py, docs/evidence/price-snapshot-20261122.json (4ecda98), deploy.sh mode 100755 (a0054a4), docs/evidence/pricing-calculator-20261122.pdf (c99fd57) |
| Line endings | .gitattributes `* text=auto`, `*.sh text eol=lf`. Repo stores LF; Windows working copy gets CRLF, so "LF will be replaced by CRLF" warnings on git add are expected and harmless |
| Remote | None (optional private GitHub repo not decided) |

## Deployed resources

| Category | Status |
| --- | --- |
| CloudFormation stacks | finops-foundation (ap-southeast-1): part 1 CREATE_COMPLETE 2026-11-20 15:40 MYT, part 2 UPDATE_COMPLETE 2026-11-20 16:05 MYT, part 3 first attempt 2026-11-20 19:23 MYT rolled back (ConfigRecorder NotStabilized, see D3), part 3 retry UPDATE_COMPLETE 2026-11-20 20:03 MYT. finops-foundation 2026-11-23 00:48 MYT UPDATE_COMPLETE (Step 2.1b, changeset: Add ResourceStateTable only). finops-framework (ap-southeast-1): CREATE_COMPLETE 2026-11-22 (Step 1.14). Step 1.15 updates: 16:43 MYT LAB + EnableSlack=true (added SlackNotifierRole), 16:52 MYT PRODUCTION + EnableSlack=true (RemediatorRole modified, no replacement), 17:03 MYT samconfig values LAB + EnableSlack=false (RemediatorRole modified, SlackNotifierRole deleted), all UPDATE_COMPLETE. 2026-11-23 01:13 MYT UPDATE_COMPLETE (Step 2.2: + CommonLayer7150a6ef09, finops-common:1). Step 2.3 deploy (+ ScannerEc2Function, + ScannerEc2LogGroup, * ScannerEc2Role). 2026-11-23 01:38 MYT UPDATE_COMPLETE (OOM fix: + CommonLayerde8a2c8713 = finops-common:2, - CommonLayer7150a6ef09, * ScannerEc2Function). Earlier: 2026-11-23 00:55 MYT UPDATE_COMPLETE (Step 2.1c, changeset: Modify on ScannerEc2/Ebs/Eip/Rds/Tags, Remediator, Reporter roles, Replacement False; no IAM resource events because the imported ARN resolves to the same string). Steps 2.4-2.7 deploys (2026-11-23 01:51, 02:09, 02:30, 02:43 MYT), each exactly + Scanner<X>Function, + Scanner<X>LogGroup, * Scanner<X>Role (Replacement False). describe-stacks 2026-11-23 02:51 MYT: finops-framework UPDATE_COMPLETE, last updated 2026-11-22T18:43:56Z; finops-foundation UPDATE_COMPLETE, last updated 2026-11-22T16:48:41Z. Framework outputs now also include CommonLayerArn arn:aws:lambda:ap-southeast-1:048792022733:layer:finops-common:2, ProfileDeployed TEST, and ScannerEc2/Ebs/Eip/Rds/TagsFunctionName (finops-scanner-ec2, -ebs, -eip, -rds, -tags). Phase 1 baseline: 9 AWS::IAM::Role resources, 19 outputs (SafetyProfileDeployed=LAB plus Name and Arn per role), no exports. DestructiveBySafetyProfile statement present with StringEquals aws:ResourceTag/finops-test=true (get-role-policy, 17:09 MYT). aws-sam-cli-managed-default (SAM artifact bucket stack) |
| Lambda layer | finops-common version 2 (arn:aws:lambda:ap-southeast-1:048792022733:layer:finops-common:2), python3.12, arm64, RetentionPolicy Delete (version 1 deleted 2026-11-23 01:38). Zip holds python/finops_common/ (7 modules), no __pycache__ (checked on version 1 with tar -tf) |
| Lambda functions | Five scanners (list-functions 2026-11-23 02:51 MYT), every one python3.12, arm64, 256 MB, 120 s, layer finops-common:2, its own role (Framework IAM roles row) and its own log group: finops-scanner-ec2, finops-scanner-ebs, finops-scanner-eip, finops-scanner-rds, finops-scanner-tags. Shared environment (Globals): PROFILE=TEST, SCAN_REGIONS=ALL, STATE_TABLE_NAME (import of finops-foundation-StateTableName), LOG_LEVEL=INFO. Per function: ec2 CPU_THRESHOLD=5, EC2_OBSERVATION_HOURS=168; ebs CONFIG_VOLUME_RULE=ec2-volume-inuse-check; rds CPU_THRESHOLD=5, RDS_OBSERVATION_HOURS=168, RDS_RECHECK_HOURS=24 (TEST forces the hour values to 1 at run time); tags REQUIRED_TAG_KEY=CostCenter; eip none |
| Scanner smoke tests (2026-11-23, every run 22 regions clean, 0 failed, 0 errors) | ec2 (request 1bfdafa2): evaluated 0, 8632 ms, 139 MB. ebs: vol-0763e2b1be7447b65 created:DETECTED (gp3, 1 GiB, est 0.003156/day, no config_inuse_check yet and no config_evidence_unavailable warning), deleted, then resolved_missing 1 to RESOLVED hits 0; 10605 ms 139 MB and 7017 ms 141 MB. eip: eipalloc-0d0ef68edb8e39e55 (18.142.75.183) created:DETECTED, route53_checked true, dns_referenced false, est 0.12/day; released, then resolved_missing 1 to RESOLVED; 13414 ms 140 MB and 7807 ms 141 MB. rds: evaluated 0, restarts_marked 0 (status-index Query permission works), 9453 ms 134 MB. tags: vol-0849349c44e52cab8 without CostCenter created:DETECTED (est 0, untagged_daily_cost_usd 0.003156); tagged CostCenter=finops-scenarios, then DETECTED->RESOLVED; deleted; 16130 ms 148 MB and 13006 ms 151 MB. Earlier ec2 runs on finops-common:1 failed (990aa935 timeout at 120 s, b8a7253f Runtime.OutOfMemory, both at 256 MB): per-thread boto3 Sessions, fixed in the layer. No smoke-test resources remain (volumes deleted, address released). The state table keeps their 3 RESOLVED records as history |
| Log groups | /aws/lambda/finops-scanner-ebs, -ec2, -eip, -rds, -tags, each retention 30 days (describe-log-groups 2026-11-23 02:51 MYT), created by the stack |
| DynamoDB tables | finops-resource-state: arn:aws:dynamodb:ap-southeast-1:048792022733:table/finops-resource-state. Foundation, DeletionPolicy/UpdateReplacePolicy Retain, ACTIVE, PAY_PER_REQUEST, default AWS owned encryption. Keys: partition resource_arn (S), sort waste_type (S) (D7). GSI status-index: partition status (S), sort last_seen (S), projection ALL, ACTIVE. Tags Project=finops-framework, CostCenter=finops-framework, finops-managed=true (list-tags-of-resource 2026-11-23). finops-approvals not yet created (Phase 3) |
| SNS topics | finops-alerts: arn:aws:sns:ap-southeast-1:048792022733:finops-alerts. Email subscription arn:aws:sns:ap-southeast-1:048792022733:finops-alerts:12683cab-5c29-4d85-8976-ebda2ba3e56e to chaimx94666@gmail.com, confirmed through the CLI on 2026-11-20 (PendingConfirmation false, ConfirmationWasAuthenticated true). finops-anomaly-raw: arn:aws:sns:ap-southeast-1:048792022733:finops-anomaly-raw (no encryption, costalerts.amazonaws.com may publish) |
| Anomaly subscription | finops-anomaly-sub: arn:aws:ce::048792022733:anomalysubscription/199fb584-9689-450f-ba1b-3399cc7942bc. IMMEDIATE, at least $1 impact, monitor 9d0358a0-..., SNS subscriber CONFIRMED |
| Budget | finops-dev-monthly: $10/month (start 2026-11-01, monthly, cost budget), IncludeCredit false, 4 notifications (ACTUAL > 50, 80, 100 %, FORECASTED > 100 %), all NotificationState OK on 2026-11-22. Subscriber EMAIL chaimx94666@gmail.com (describe-subscribers-for-notification). Email verification 1/1 Verified 2026-11-22 (D5). Spend MTD $0.04 (0.44 %) |
| S3 buckets | finops-audit-048792022733-ap-southeast-1 (arn:aws:s3:::finops-audit-048792022733-ap-southeast-1): Retain, Block Public Access all on, SSE-S3 AES256, versioning Enabled, BucketOwnerEnforced. Policy: CloudTrail write to cloudtrail/ (trail/finops-trail only), Config write to config/ (this account only), explicit deny on DeleteObject/DeleteObjectVersion under remediation-audit/* (ProtectAuditRecords=true). Deny tested 2026-11-20: chai-admin delete got AccessDenied "explicit deny in a resource-based policy". Test object kept on purpose: remediation-audit/_protection-test/protection-test.txt. Also aws-sam-cli-managed-default-samclisourcebucket-zwovxlnz89o7 (SAM artifacts only) |
| CloudTrail | finops-trail: arn:aws:cloudtrail:ap-southeast-1:048792022733:trail/finops-trail. Multi-region, management events (All), global service events, log file validation on, prefix cloudtrail/. Pre-check showed no other trail. IsLogging true, first delivery 2026-11-20 16:12 MYT, no delivery error, files for ap-southeast-1 and us-east-1 |
| Secrets | finops/approval-signing-key: arn:aws:secretsmanager:ap-southeast-1:048792022733:secret:finops/approval-signing-key-u7S9Ix (64 alphanumeric characters, Retain) |
| Stack exports | finops-foundation-AlertsTopicArn, finops-foundation-AnomalyRawTopicArn, finops-foundation-SigningKeySecretArn, finops-foundation-AuditBucketName, finops-foundation-AuditBucketArn, finops-foundation-StateTableName (finops-resource-state), finops-foundation-StateTableArn (2026-11-23). list-imports on StateTableArn: finops-framework. finops-framework has no exports |
| Foundation outputs (sam deploy output 2026-11-23 00:48 MYT, status UPDATE_COMPLETE) | AnomalyMonitorArn arn:aws:ce::048792022733:anomalymonitor/9d0358a0-592b-4537-bbb5-cd3fe48f40e6; AlertsTopicArn arn:aws:sns:ap-southeast-1:048792022733:finops-alerts; AuditBucketName finops-audit-048792022733-ap-southeast-1; AuditBucketArn arn:aws:s3:::finops-audit-048792022733-ap-southeast-1; SigningKeySecretArn arn:aws:secretsmanager:ap-southeast-1:048792022733:secret:finops/approval-signing-key-u7S9Ix; AnomalyRawTopicArn arn:aws:sns:ap-southeast-1:048792022733:finops-anomaly-raw; AnomalySubscriptionArn arn:aws:ce::048792022733:anomalysubscription/199fb584-9689-450f-ba1b-3399cc7942bc; TrailArn arn:aws:cloudtrail:ap-southeast-1:048792022733:trail/finops-trail; StateTableName finops-resource-state; StateTableArn arn:aws:dynamodb:ap-southeast-1:048792022733:table/finops-resource-state |
| AWS Config | Recorder `default` (role AWSServiceRoleForConfig, D3): recording true, last status SUCCESS, CONTINUOUS, resource types AWS::EC2::Instance, AWS::EC2::Volume, AWS::EC2::EIP, AWS::RDS::DBInstance, global types off. Delivery channel `default` to finops-audit-048792022733-ap-southeast-1, prefix config. Rules (all ACTIVE): ec2-volume-inuse-check (EC2_VOLUME_INUSE_CHECK, Volume), eip-attached (EIP_ATTACHED, EIP), required-tags (REQUIRED_TAGS, tag1Key CostCenter, Instance/Volume/RDS) |
| Schedules | None |

## Parameter values

Foundation values are deployed (finops-foundation). Framework values marked deployed are live in finops-framework; the rest are added with the Lambdas that use them.

| Parameter | Value | Source |
| --- | --- | --- |
| CreateAnomalyMonitor | false | An AWS-services monitor already exists (day-1 check) |
| ExistingMonitorArn | arn:aws:ce::048792022733:anomalymonitor/9d0358a0-592b-4537-bbb5-cd3fe48f40e6 | Day-1 check |
| CreateAccountWide | true (ap-southeast-1 only) | Plan, global conventions |
| ProtectAuditRecords | true | Plan default |
| Mode / SafetyProfile / AllowAutoDestructive | DRY_RUN / LAB / false | Plan defaults |
| AlertEmail | chaimx94666@gmail.com | User decision |
| ApproverEmail | diona4800@gmail.com (parameter added in Phase 3 with the finops-approvals topic) | User decision |
| Stack tags | Project=finops-framework, finops-managed=true, CostCenter=finops-framework (confirmed 2026-11-20) | samconfig.toml |
| FoundationStackName | finops-foundation (deployed) | samconfig.toml [framework] |
| SafetyProfile (deployed) | LAB | samconfig.toml [framework]. PRODUCTION deployed only for the Step 1.15 run (16:52-17:03 MYT) |
| Profile (framework, deployed) | TEST | samconfig.toml [framework], for the build (Phases 2-3). Set back to STANDARD for the final Phase 4 deployment |
| ScanRegions (framework, deployed) | ALL (resolves to the 22 enabled regions: af-south-1, ap-east-1, ap-east-2, ap-northeast-1/2/3, ap-south-1/2, ap-southeast-1/2/5, ca-central-1, eu-central-1, eu-north-1, eu-west-1/2/3, sa-east-1, us-east-1/2, us-west-1/2) | samconfig.toml [framework] |
| EnableSlack (framework, deployed) | false | samconfig.toml [framework]. true only for the Step 1.15 runs (16:43-17:03 MYT) |
| Static price table | Dated 2026-11-22, Price List API, ap-southeast-1 and us-east-1 (e.g. t3.micro 0.0132/0.0104 USD per hour, gp3 0.096/0.080 USD per GB-month, public IPv4 0.005 USD per hour). RDS backup storage 0.095 provisional | docs/design-document.md Section 10, docs/evidence/price-snapshot-20261122.json |
| Thresholds (STANDARD) | CpuThreshold 5%, Ec2ObservationHours 168, RdsObservationHours 168, RdsRecheckHours 24, EbsGraceDays 14, EipGraceDays 7, RdsEscalateAfterStops 3 | Plan. Deployed as framework parameters (template defaults): CpuThreshold 5, Ec2ObservationHours 168, RdsObservationHours 168, RdsRecheckHours 24. Profile=TEST makes the three hour values 1 at run time. EbsGraceDays, EipGraceDays and RdsEscalateAfterStops are added with the remediator in Phase 3 |
| Scanner rules (design document Section 13) | 50% metric coverage needed (else UNKNOWN); 300 s periods for windows up to 24 h, 3600 s above; EC2 judged only after running the whole window; EIP: Route 53 failure gives UNKNOWN for every address; tags: blank CostCenter counts as missing, est_daily_cost_usd 0 with untagged_daily_cost_usd kept | Choices within the plan, not deviations |

## Milestone M1 exit check

| Check | Status |
| --- | --- |
| Budget exists with alert recipients set | **Passed 2026-11-22.** describe-budget: 10.0 USD, IncludeCredit false, MONTHLY. 4 notifications (ACTUAL 50/80/100, FORECASTED 100), subscriber EMAIL chaimx94666@gmail.com. Console: 4 alerts, recipient Pending at first, verified through Resend verification and the emailed link while signed in as chai-admin, now 1/1 Verified (D5) |
| Every SNS email subscription confirmed through the CLI, with ConfirmationWasAuthenticated=true | **Passed 2026-11-22.** finops-alerts is the only email subscription in Phase 1: re-checked 2026-11-22, PendingConfirmation false, ConfirmationWasAuthenticated true, endpoint chaimx94666@gmail.com. finops-approvals is created in Phase 3 and checked under M3 |
| Anomaly monitor Active, and the subscription points at the right monitor | **Passed 2026-11-22 (evidence per D6).** get-anomaly-subscriptions: finops-anomaly-sub → monitor 9d0358a0-..., IMMEDIATE, SNS subscriber finops-anomaly-raw CONFIRMED. Console subscription page: Individual alerts, $1.00, attached monitor Default-Services-Monitor (AWS services, all services). Monitor running: LastEvaluatedDate 2026-11-22T05:24:06Z, monitor page shows spend MTD $0.04 and 0 anomalies. The console has no Active/status field |
| Config rules returning evaluations | **Passed 2026-11-20.** Rules ACTIVE. Recording proven: test volume vol-04fab5337b863f766 created 20:05:58, ResourceDiscovered 20:06:55, deleted by chai-admin 20:19:44 (CloudTrail), ResourceDeleted 20:21:19. Deleted before rule results were read. Retest passed 2026-11-20: vol-0a5be94368a974014 (gp3 1 GiB, no CostCenter tag) reported NON_COMPLIANT by ec2-volume-inuse-check and required-tags at 21:02:40; volume deleted afterwards (describe-volumes returns InvalidVolume.NotFound) |
| CloudTrail log files landing in the audit bucket | Passed 2026-11-20 (ap-southeast-1 and us-east-1 .json.gz files under cloudtrail/AWSLogs/048792022733/CloudTrail/) |
| Signing-key secret exists with a generated value | Passed 2026-11-20 (created by GenerateSecretString; describe-secret confirms it exists) |
| Least-privilege simulator matrix passes under LAB and PRODUCTION | **Passed 2026-11-22.** scripts/iam_matrix.py (SimulatePrincipalPolicy, 280 cases over all 10 roles incl. SlackNotifier). LAB 16:48 MYT: 280 passed, 0 failed, 0 skipped (105 allowed, 167 implicitDeny, 8 explicitDeny). PRODUCTION 16:58 MYT: 280 passed, 0 failed, 0 skipped. Only rows 164-167 differ (remediator DeleteVolume ap-southeast-1 and us-east-1, ReleaseAddress, DeleteDBInstance on finops-test=true: allowed under LAB, implicitDeny under PRODUCTION). finops-exclude=true writes explicitDeny under both. get-role-policy under PRODUCTION showed no DestructiveBySafetyProfile Sid, DenyWritesOnExcluded present. Evidence: docs/evidence/iam-matrix-LAB-20261122-1648.md/.csv and iam-matrix-PRODUCTION-20261122-1658.md/.csv. Report note: "missing context" on deny rows means the tag was not supplied, i.e. the untagged case being tested |
| Design document committed (including the transition table and the conditional-write rule) | **Passed 2026-11-22** (commit 4ecda98, docs/design-document.md): versions incl. SAM CLI 1.171.0, parameters, tags, thresholds with rationale, detection rules, scanner results, key schemas, conditional-write rule, full transition table, mode table, IAM matrix with 280/280 results, static price table dated 2026-11-22, cost formulas, future work, D1-D4 |
| ./deploy.sh succeeds from a clean checkout, and samconfig.toml holds no secrets | **Passed 2026-11-22.** Fresh `git clone` to C:\Users\Maxcm\finops-clean-test (Git Bash), `./deploy.sh`: session check OK (chai-admin), "No secret values found.", foundation.yaml valid, template.yaml valid SAM template, "No changes to deploy" for finops-foundation and finops-framework, both UPDATE_COMPLETE, SafetyProfile LAB, all finops-alerts subscriptions confirmed, Done. Clone removed afterwards |
| Pricing Calculator estimate recorded against the cost table | **Passed 2026-11-22.** Public calculator, Asia Pacific (Singapore): A1 Secrets 0.81, A2 Config 0.61, B1 EC2 t3.micro x2 150 h 3.96, B2 long run 1.48, B3 c5d.large 1 h 0.11, B4 m5.large 24 h 2.88, B5 EBS gp3 20 GB 1.92, B6 RDS db.t4g.micro 96 h 5.16; total 16.93 per month. Project total 18.56 USD, 21.56 with every remaining item at its plan ceiling, against the plan's 20 to 25. Only A2 Config is above its plan line (2.25 vs 1 to 2). First B6 entry showed 49.69 (hidden extra charge), corrected to 5.16 before export. Evidence: docs/evidence/pricing-calculator-20261122.pdf, share link https://calculator.aws/#/estimate?id=5a8eda171678586bf3961be04fecdbe1a2a54f17 (valid one year), design document Section 10.1 |

## Live test resources (Step 2.8, created 2026-11-23, all tagged finops-test=true). **All torn down 2026-11-23 11:33-11:38 MYT** (Step 2.8f)

| Resource | ID | Notes |
| --- | --- | --- |
| Idle t3.micro finops-m2-idle (**terminated**) | i-0d307ce1738c30834 | ap-southeast-1a, subnet-0727b1b06f72ff469, no public IP, standard credits, IMDSv2 required, AL2023 x86_64 via resolve:ssm. LaunchTime 2026-11-23T02:16:11Z. CPU about 0.18-0.22% |
| Busy t3.micro finops-m2-busy (**terminated**) | i-00822b9cff68cd0f9 | Same settings plus user data scenarios/busy-load.sh (one process spinning 0.18 s per second). LaunchTime 2026-11-23T02:16:14Z. CPU 9.32% in the first full 5-minute period. Has vol-03b004e2dce01ac95 attached as /dev/sdf (S2n shape) |
| Loose volume finops-m2-loose (**deleted**) | vol-03b004e2dce01ac95 | 1 GiB gp3, ap-southeast-1a. Was attached to the busy instance; detached by its termination, then deleted. Record RESOLVED |
| Excluded volume finops-m2-excluded (**deleted**) | vol-007309f575d3ca645 | 1 GiB gp3, finops-exclude=true. Record stays EXCLUDED as history (clear-down only touches DETECTED records) |
| us-east-1 volume finops-m2-loose-us | vol-061bb9b4fa9b7333f | **Deleted** in Step 2.8d. Record RESOLVED |
| Elastic IP finops-m2-eip (**released**) | eipalloc-0bc2fcabda722d9be (13.251.78.247) | Record RESOLVED after release (eip run resolved_missing 2) |
| Elastic IP finops-m2-eip-dns (**released**) | eipalloc-0e3d19ad8b4d5bbfa (3.0.173.25) | dns_referenced true while it existed. Record RESOLVED after release |
| Route 53 private hosted zone finops-m2.internal | Z0704135CXNKQE503QDC | On vpc-0a871a0551e45c976 (default VPC, ap-southeast-1). A record app.finops-m2.internal. 3.0.173.25. Created 10:21 MYT. A record deleted, then the zone deleted at 11:33 MYT, inside the 12 h free window. list-hosted-zones shows 0 named finops-m2.internal. |
| Test role finops-test-scanner-ebs-blocked | (deleted) | Created and deleted in Step 2.8d (NoSuchEntity confirmed) |
| Teardown check (2026-11-23 11:38 MYT) | — | ap-southeast-1 and us-east-1: 0 instances (pending/running/stopping/stopped), 0 volumes, 0 addresses; 0 hosted zones named finops-m2.internal. Follow-up scanner runs: eip resolved_missing 2; ebs evaluated 0; ec2 evaluated 2 (terminated instances are still listed for about 1 h, CLEAR inactive, unchanged). State table by status-index: DETECTED 0, EXCLUDED 1, RESOLVED 8 (3 smoke-test + 5 M2) |

## Milestone M2 exit check — **PASSED 2026-11-23 11:38 MYT** (9 of 9)

| Check | Status |
| --- | --- |
| All unit tests pass | **Passed 2026-11-23 02:51 MYT:** `python -m pytest -q` 164 passed (layer 70, ec2 26, ebs 14, eip 13, rds 28, tags 13), local Python 3.12, pytest + moto only. Covers every Phase 2 unit case the plan lists: positive and negative per scanner, clear-down, stopped outside the framework to RESOLVED, failed region untouched, running instance with missing metrics UNKNOWN, lost conditional write skipped, RDS restart over RdsRecheckHours, instance-store root |
| TEST profile: idle t3.micro, loose 1 GiB volume and unassociated Elastic IP all detected | **Passed 2026-11-23:** loose volume vol-03b004e2dce01ac95 created:DETECTED 10:30 MYT (config_inuse_check NON_COMPLIANT recorded as Config evidence); Elastic IP eipalloc-0bc2fcabda722d9be created:DETECTED 10:30 MYT; idle t3.micro i-0d307ce1738c30834 created:DETECTED 11:27 MYT (request 7ef58050, cpu_average 0.195, storage_class ebs, est 0.3168/day, 137 MB) |
| A busy t3.micro is not detected | **Passed 2026-11-23 11:27 MYT:** i-00822b9cff68cd0f9 (about 9% CPU from scenarios/busy-load.sh) gave CLEAR; no record created (get-item null) |
| Attaching the loose volume turns its record RESOLVED on the next run | **Passed 2026-11-23 10:33 MYT:** vol-03b004e2dce01ac95 attached to i-00822b9cff68cd0f9, next ebs run resolved_missing 1, record RESOLVED hits 0 |
| Stopping the idle t3.micro by hand turns its record RESOLVED on the next run | **Passed 2026-11-23 11:29 MYT:** stop-instances by hand, next ec2 run (request 14578e2f, 139 MB) DETECTED->RESOLVED, hits 0 |
| us-east-1 blocked for one run (deny on a test copy of the role): its records stay unchanged | **Passed 2026-11-23 10:45 MYT (Option A, test copy of the role):** finops-test-scanner-ebs-blocked = ScannerEbsRole's inline policy finops-scanner-ebs copied + Deny ec2:DescribeVolumes when aws:RequestedRegion=us-east-1. The us-east-1 volume was deleted first, so a wrong clear-down would have resolved it. Blocked run: regions_failed us-east-1 (UnauthorizedOperation, explicit deny), 21 clean, resolved_missing 0, record still DETECTED hits 2. Real role restored: 22 clean, resolved_missing 1, record RESOLVED hits 0. Function role back to finops-framework-ScannerEbsRole-xctIdqYUKDb2; test role deleted |
| A loose volume in us-east-1 is detected from the home-region function | **Passed 2026-11-23 10:30 MYT:** vol-061bb9b4fa9b7333f created:DETECTED with region us-east-1 by finops-scanner-ebs in ap-southeast-1 |
| An Elastic IP with a matching Route 53 A record is flagged dns_referenced=true | **Passed 2026-11-23 10:30 MYT:** eipalloc-0e3d19ad8b4d5bbfa (3.0.173.25) DETECTED with dns_referenced true and dns_records app.finops-m2.internal. (private zone Z0704135CXNKQE503QDC); the other address false; route53_checked true |
| A resource tagged finops-exclude=true is recorded as EXCLUDED | **Passed 2026-11-23 10:30 MYT:** vol-007309f575d3ca645 (finops-exclude=true) created:EXCLUDED, then unchanged on later runs |

## Deviations from Plan 6.0_Final

| ID | Deviation | Reason | Effect | Accepted |
| --- | --- | --- | --- | --- |
| D1 | AWS Organizations created (management account only) | IAM Identity Center permission sets need an organization instance. An account instance doesn't support AWS account access | None on stack design. Compute Optimizer opted in for "this account only" | 2026-11-09 |
| D2 | Project and CostCenter cost allocation tags activated after the first foundation deploy, not on day 1 | AWS lists a tag key for activation only after it is applied to a resource (up to 24 hours), so a new untagged account has nothing to activate | Activate within about 24 hours of the first foundation deploy, then backfill to the start of the month. No tagged cost history lost. **Closed 2026-11-22:** activated and backfilled from 2026-11-01 (SUCCEEDED) | 2026-11-09 |
| D3 | AWSServiceRoleForConfig not managed by finops-foundation; the recorder references it by ARN | First part 3 deploy (2026-11-20 19:23) failed: the delivery channel depended on the recorder, but CloudFormation counts a recorder as created only once it records, which needs a channel (deadlock, NotStabilized after ~30 min). Rollback kept the role (DeletionPolicy Retain), so creating it again would fail with "role name has been taken" | None on behaviour. Template fixed: no channel-to-recorder dependency; rules depend on both. Service-linked role is account-wide, so the us-east-1 test deploy also uses it. Retry deployed cleanly 2026-11-20 20:03 | 2026-11-20 |
| D4 (temporary, open) | template.yaml references resources that later phases create by ARNs built from the plan's fixed names (!Sub), not Fn::ImportValue: finops-resource-state table and status-index, finops-reports-048792022733-ap-southeast-1 bucket, finops-approvals topic, finops/slack-webhook secret (foundation); finops-approvals table, finops-remediator function, /aws/lambda/finops-* log groups (framework) | Plan says the framework reads foundation outputs through Fn::ImportValue, but those exports don't exist until Phases 2-4, and importing a missing export fails the deploy. IAM accepts policies naming resources that don't exist yet, so the M1 simulator matrix can still run now | Existing resources (finops-alerts, signing key, audit bucket) already use Fn::ImportValue. Each !Sub ARN switches to Fn::ImportValue (foundation) or !GetAtt (framework) in the phase that creates the resource. Closes when no !Sub-built ARN remains. **Progress 2026-11-23:** finops-resource-state and status-index now imported from finops-foundation-StateTableArn in all 7 roles (commit 7e2777a). Steps 2.3-2.7: all five scanner roles' OwnLogGroup now !GetAtt Scanner<X>LogGroup.Arn. Remaining: reports bucket, finops-approvals topic, finops/slack-webhook secret (foundation); finops-approvals table, finops-remediator function, and the remediator, approval-handler, anomaly-processor, reporter and slack-notifier log groups (framework) | 2026-11-22 (Option A) |
| D5 | Budget recipient email verified through the console link (Resend verification, then the emailed link while signed in as chai-admin) | AWS Budgets has required verification for recipients added from 2026-09-30, after the plan was written. Unverified recipients get no budget alerts. Not an SNS subscription, so the plan's CLI-only confirmation rule doesn't apply, and the link only works for a user signed in to this account | Budget alerts now delivered. Any new budget recipient (or a new account) needs the same one-time verification; deploy.sh can't do it | 2026-11-22 |
| D6 | M1 "anomaly monitor shows Active" checked with other evidence | The Cost Anomaly Detection console no longer shows a status field for monitors (list or details page), and the API has none | Evidence used instead: LastEvaluatedDate today (CLI), month-to-date spend shown on the monitor page, subscription attached. No effect on the build | 2026-11-22 |
| D7 | finops-resource-state has sort key waste_type in addition to the plan's partition key resource_arn | With resource_arn alone, two waste types on one resource (S1 idle + untagged, S4 idle + untagged) collide under attribute_not_exists and the second finding is lost, but Phase 5 scores resource and waste-type pairs separately. Rejected: concatenated single key (no per-resource Query), map of findings in one item (status-index can't index it) | Partition key, attributes, status-index, conditional-write rule and IAM unchanged. Each pair has its own status, so tagging can proceed while the idle finding waits for approval. All state-table GetItem/UpdateItem calls pass both keys. finops-approvals gains a waste_type attribute in Phase 3 (design document 5.2). Design document 5.1, 5.2, 6 and 12 updated (7e2777a) | 2026-11-23 |

## Open issues

1. If a Gmail address returns ConfirmationWasAuthenticated=false after CLI confirmation, the plan says to switch to an address the mail provider doesn't scan.
2. AWS console UI was refreshed around 2026-11-12 (new navigation bar; Amazon Q in the console renamed "AWS assistant" on 2026-11-05). No effect on the templates or CLI steps. Console paths in instructions may need adjusting from screenshots.
3. Within-spec IAM choices made in Step 1.14 (for the design document's IAM matrix): every scanner has ec2:DescribeRegions for the region loop; cloudwatch:GetMetricData only on the EC2 and RDS scanners; no logs:CreateLogGroup on any role, because the framework creates each log group with 30-day retention.
4. **Closed 2026-11-23 (D7):** state-table key settled as resource_arn + sort key waste_type, before the table was created.
5. Price table follow-ups for Phase 2: re-check RDS backup storage (0.095) with an engine filter; instance types outside the table get an "unknown" estimate (design choice in Section 10, not in the plan); gp3 above baseline IOPS/throughput is under-costed. Also: two us-east-1 RDS snapshot rows came from UnusedBox: usage types (db.t4g.micro MySQL, db.t3.micro PostgreSQL); their values 0.016 and 0.018 match on-demand rates, so they were kept in finops_common/prices.py.
6. deploy.sh additions still due: SLACK_WEBHOOK_URL handling with the SlackWebhookUrl parameter (W11), region and test-deployment overrides for the us-east-1 clean-deploy test (Phase 4). Templates are validated without --lint, because cfn-lint gives a false-positive W1030 on foundation.yaml (empty ExistingMonitorArn default).
7. Check AWS Config's real monthly cost in Cost Explorer once December 2026 data exists; the calculator assumption (0.61/month) is above the plan's 1 to 2 USD project figure.

8. AWS Billing and Cost Management notifications move to AWS User Notifications from September 2026 with new sender addresses. If budget or anomaly emails stop arriving, check Gmail filters for the new senders.

9. Lambda memory headroom: scanners peak at 134-151 MB of 256 MB over 22 regions (Step 2.3-2.7 smoke tests). Keep the shared boto3 Session rule in finops_common.regions; per-thread Sessions reached about 600 MB.
10. Manual invokes: use `aws lambda invoke ... --cli-read-timeout 150`. With the default 60 s, the CLI retries a slow invoke, which runs the function twice.
11. EXCLUDED records stay EXCLUDED after their resource is deleted (clear-down only touches DETECTED, by the Section 7 table). The reporter (Phase 4) should count EXCLUDED findings only for resources that still exist, or report them as history.
12. Terminated EC2 instances stay in DescribeInstances for about 1 h and are evaluated as CLEAR (inactive). Expected, and no write results.

Closed: Lambda quota approved (1000); Cost Explorer data ready; AlertEmail/ApproverEmail decided.
