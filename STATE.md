# STATE.md — FinOps Framework FYP build

Last updated: 2026-11-20 15:40 MYT (resumed session; quota approved, Cost Explorer live, emails decided)
Build spec: FYP Development Plan 6.0_Final. Intent: Investigation Report (TP071180).
All values below come from console screens and command output pasted during the session, not from memory.

## Where we are

- **Phase:** 1 — Environment, governance and IAM
- **Done:** account, root security, IAM Identity Center, billing access, Cost Explorer, anomaly monitor check, Compute Optimizer, Lambda quota request, local toolchain, CLI SSO profile, repository and venv
- **Not started:** both SAM stacks, design document, least-privilege test, Pricing Calculator estimate

## Exact next step

**Step 1.11:** deploy foundation part 2 (audit bucket finops-audit-048792022733-ap-southeast-1 + CloudTrail finops-trail) with `sam deploy --config-env foundation`. Then check that log files land, and test the remediation-audit/ delete deny.
After that: part 3 (Config recorder + rules).
From 2026-11-21 about 15:40 MYT: check Billing → Cost allocation tags for Project and CostCenter, activate them, then backfill (D2).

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
| Framework IAM roles | None yet. They will be created by finops-framework |

## Billing and cost services

| Item | Status |
| --- | --- |
| Cost Explorer | Enabled 2026-11-09 about 21:27 MYT. Data viewable, showing $0.00 (checked 2026-11-20) |
| Cost allocation tags (Project, CostCenter) | Not activated. Activate after the first foundation deploy, then backfill (Deviation D2) |
| Anomaly monitor (existing, AWS-created) | Default-Services-Monitor, type DIMENSIONAL (AWS services), arn:aws:ce::048792022733:anomalymonitor/9d0358a0-592b-4537-bbb5-cd3fe48f40e6. Checked from the CLI via us-east-1 |
| Anomaly subscription (existing, AWS-created) | Default-Services-Subscription, email chaimx94666@gmail.com. Left unchanged |
| Compute Optimizer | Opted in, this account only, status Active. Enhanced infrastructure metrics off. Organizations trusted access not enabled, so the org-level account table shows "Cannot get accounts" (expected) |
| Lambda Concurrent executions (ap-southeast-1) | Increase approved, case closed. Applied value 1000 (reported 2026-11-20) |
| AWS Budget finops-dev-monthly | Not created yet (foundation) |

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
| Branch / last commit | main / 107c7da "Initialise finops-framework repository" |
| Folders | src/, layers/common/, tests/, scenarios/, docs/ (empty, so not yet tracked) |
| Tracked files | .gitignore, requirements-dev.txt, STATE.md |
| Remote | None (optional private GitHub repo not decided) |

## Deployed resources

| Category | Status |
| --- | --- |
| CloudFormation stacks | finops-foundation (ap-southeast-1), CREATE_COMPLETE 2026-11-20 15:40 MYT, part 1. aws-sam-cli-managed-default (SAM artifact bucket stack) |
| Lambda functions | None |
| DynamoDB tables | None |
| SNS topics | finops-alerts: arn:aws:sns:ap-southeast-1:048792022733:finops-alerts. Email subscription arn:aws:sns:ap-southeast-1:048792022733:finops-alerts:12683cab-5c29-4d85-8976-ebda2ba3e56e to chaimx94666@gmail.com, confirmed through the CLI on 2026-11-20 (PendingConfirmation false, ConfirmationWasAuthenticated true). finops-anomaly-raw: arn:aws:sns:ap-southeast-1:048792022733:finops-anomaly-raw (no encryption, costalerts.amazonaws.com may publish) |
| Anomaly subscription | finops-anomaly-sub: arn:aws:ce::048792022733:anomalysubscription/199fb584-9689-450f-ba1b-3399cc7942bc. IMMEDIATE, at least $1 impact, monitor 9d0358a0-..., SNS subscriber CONFIRMED |
| Budget | finops-dev-monthly: $10/month, IncludeCredit false, emails to AlertEmail at 50/80/100% actual and 100% forecast |
| S3 buckets | aws-sam-cli-managed-default-samclisourcebucket-zwovxlnz89o7 (SAM artifacts only) |
| Secrets | finops/approval-signing-key: arn:aws:secretsmanager:ap-southeast-1:048792022733:secret:finops/approval-signing-key-u7S9Ix (64 alphanumeric characters, Retain) |
| Stack exports | finops-foundation-AlertsTopicArn, finops-foundation-AnomalyRawTopicArn, finops-foundation-SigningKeySecretArn |
| Schedules | None |

## Parameter values

Nothing is deployed yet. These are the values decided so far for the first deploy.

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
| Thresholds (STANDARD) | CpuThreshold 5%, Ec2ObservationHours 168, RdsObservationHours 168, RdsRecheckHours 24, EbsGraceDays 14, EipGraceDays 7, RdsEscalateAfterStops 3 | Plan. Not deployed |

## Milestone M1 exit check

| Check | Status |
| --- | --- |
| Budget exists with alert recipients set | finops-dev-monthly created 2026-11-20. Recipient check at M1 |
| Every SNS email subscription confirmed through the CLI, with ConfirmationWasAuthenticated=true | finops-alerts: passed 2026-11-20. finops-approvals (Phase 3): pending |
| Anomaly monitor Active, and the subscription points at the right monitor | Subscription finops-anomaly-sub points at monitor 9d0358a0-... (checked 2026-11-20). Confirm Active status in the console at M1 || Config rules returning evaluations | Pending |
| CloudTrail log files landing in the audit bucket | Pending |
| Signing-key secret exists with a generated value | Pending |
| Least-privilege simulator matrix passes under LAB and PRODUCTION | Pending |
| Design document committed (including the transition table and the conditional-write rule) | Pending |
| ./deploy.sh succeeds from a clean checkout, and samconfig.toml holds no secrets | Pending |
| Pricing Calculator estimate recorded against the cost table | Pending |

## Deviations from Plan 6.0_Final

| ID | Deviation | Reason | Effect | Accepted |
| --- | --- | --- | --- | --- |
| D1 | AWS Organizations created (management account only) | IAM Identity Center permission sets need an organization instance. An account instance doesn't support AWS account access | None on stack design. Compute Optimizer opted in for "this account only" | 2026-11-09 |
| D2 | Project and CostCenter cost allocation tags activated after the first foundation deploy, not on day 1 | AWS lists a tag key for activation only after it is applied to a resource (up to 24 hours), so a new untagged account has nothing to activate | Activate within about 24 hours of the first foundation deploy, then backfill to the start of the month. No tagged cost history lost | 2026-11-09 |

## Open issues

1. If a Gmail address returns ConfirmationWasAuthenticated=false after CLI confirmation, the plan says to switch to an address the mail provider doesn't scan.
2. AWS console UI was refreshed around 2026-11-12 (new navigation bar; Amazon Q in the console renamed "AWS assistant" on 2026-11-05). No effect on the templates or CLI steps. Console paths in instructions may need adjusting from screenshots.

Closed: Lambda quota approved (1000); Cost Explorer data ready; AlertEmail/ApproverEmail decided.
