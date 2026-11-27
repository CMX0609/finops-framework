# FYP Development Plan 6.0\_Final

Nov 1, 2026 · @Chai

## Change log from Plan 5.0

The final review of Plan 5.0 found three small gaps and no architectural issues, and all three are fixed here. It recommended keeping them for the design document, but you asked for one complete final plan, so they are written straight into the phases that need them. This is the plan to build from: anything further is caught by the unit tests and milestone checks.

| # | Gap | Exists in 5.0? | What changed in 6.0 |
| --- | --- | --- | --- |
| 1 | S6 can't come from the scenario stack | Yes. A CloudFormation stack creates resources only in its own region, so the Singapore scenario stack can't make the us-east-1 volume | Scenario template takes a ScenarioSet parameter. ALL in ap-southeast-1, S6\_ONLY in us-east-1. teardown-scenarios.sh removes both stacks and finops-test=true snapshots in both regions |
| 2 | The sweep can't find a record's token | Yes. The state table held no token, and finops-approvals is keyed by token | New approval\_token attribute on finops-resource-state, set in the same write that moves the record to PENDING\_APPROVAL |
| 3 | 32 hours may be too short for Compute Optimizer | Yes, with a nuance. EC2 needs 30 hours of metrics. AWS's "up to 24 hours" applies to the first analysis after opt-in, and the idle finding needs low use across a 14-day lookback ([AWS FAQ](https://aws.amazon.com/compute-optimizer/faqs/)) | Long run continues until both recommendations appear, capped at 56 hours (about $0.70 more). Expected result worded loosely: S1 may come back Optimized or Over-provisioned rather than Idle |
| 4 | Mail provider keeps clicking the confirmation link | Advice from the review, not a gap | M1 says to use an address the provider doesn't scan if ConfirmationWasAuthenticated keeps coming back false |

## Purpose and confirmed decisions

This is the final development plan. It builds the event-driven serverless FinOps framework in a new AWS account across five phases over 16 weeks, and keeps total spend under the $100 starting credit. Each phase lists every resource, which stack holds it, and how it is configured. Detailed step-by-step instructions follow once you say "start development".

| # | Decision | Choice |
| --- | --- | --- |
| 1 | Account | Sign up for AWS (advanced), Paid plan, Basic support |
| 2 | Home region | ap-southeast-1 (Singapore). us-east-1 used to prove cross-region scanning and for the clean-deploy test |
| 3 | Trusted Advisor | Replaced by AWS Compute Optimizer in the build. Reported as a limitation, with Business Support+ ($29 per month minimum) as the upgrade option |
| 4 | Dashboard | CloudFront with Chart.js as primary. Amazon Quick trial for screenshots only, cancelled within 5 days |
| 5 | Alerts | Email from Phase 1, including a finding digest in every mode. Slack added at the end of Phase 3 to meet R11. Ticketing stays future work |
| 6 | Infrastructure as Code | AWS SAM from Phase 1, as two stacks: finops-foundation and finops-framework |
| 7 | Scanner scope | Four core scanners plus tag enforcement. Extra scanners only if time allows |
| 8 | Cost ceiling | Under the $100 credit, or $200 if the console onboarding activities are completed |
| 9 | Destructive actions | Never automatic by default. Delete and release always pass the approval gate unless AllowAutoDestructive=true |
| 10 | Operating profile | SafetyProfile=LAB during the build. PRODUCTION is the restricted profile that answers R6 |
| 11 | Secrets | Two Secrets Manager secrets, both created by the foundation stack: a generated signing key, and the Slack webhook only once Slack is switched on. No SSM SecureString, and no secret value in Git |
| 12 | Price data | A static price table in finops-common, the same for scanners, reporter and the recovery rate. No live Pricing API calls |
| 13 | State writes | Every write to the state table is conditional, from scanners and remediator alike |

The schedule follows the IR's Figure 3, with Phase 4 and Phase 5 overlapping in W14.

| Phase | Weeks | Dates | Milestone |
| --- | --- | --- | --- |
| 1 Environment, governance and IAM | W1 to W3 | 2 to 22 Nov 2026 | M1 Design complete |
| 2 State store and core scanners | W4 to W7 | 23 Nov to 20 Dec 2026 | M2 Scanners validated |
| 3 Scheduling, alerting and remediation | W8 to W11 | 21 Dec 2026 to 17 Jan 2027 | M3 Pipeline live |
| 4 Reporting, dashboard and packaging | W12 to W14 | 18 Jan to 7 Feb 2027 | M4 Stack deployable |
| 5 Evaluation and final submission | W14 to W16 | 1 to 21 Feb 2027 | M5 Final submission |

Phase 3 spans the year-end break, so its remediator work is front-loaded into December. It is also the heaviest phase, so Slack is the last item of W11 and the first thing to slip.

## Changes from the IR architecture

Eleven changes separate this build from the architecture in the Investigation Report, and none of them alters the three-layer design. Each one names the reason, what the build does instead, and how the final report should handle it.

| Change | Reason | Effect on the build | Final report treatment |
| --- | --- | --- | --- |
| Sign up for AWS (advanced) | The new route picks the region for you, has no multi-Region features or Trusted Advisor, and has no root user. It can turn on advanced features later, but a Builder ID still owns the account ([AWS docs](https://docs.aws.amazon.com/accounts/latest/reference/sign-up-for-aws.html)) | Root user, region choice and cross-region scanning available from day one | Implementation chapter, one paragraph |
| Paid plan, not Free plan | The Free plan closes the account after 6 months or when credits run out ([AWS News Blog](https://aws.amazon.com/blogs/aws/aws-free-tier-update-new-customers-can-get-started-and-explore-aws-with-up-to-200-in-credits)) | A budget alarm replaces the Free plan's protection | Implementation chapter, cost controls |
| Trusted Advisor replaced by Compute Optimizer | Basic and Developer Support show no cost optimization checks. The API needs Business Support+ or higher ([AWS docs](https://docs.aws.amazon.com/awssupport/latest/user/trusted-advisor-check-reference.html)) | Compute Optimizer used as an independent cross-check in Phase 5 | Limitation, plus Business Support+ at $29 per month as the upgrade option |
| CloudFront and Chart.js dashboard as primary | The Amazon Quick trial is a 30-day Enterprise trial, then $40 per user per month plus $250 per month for the account ([AWS pricing](https://aws.amazon.com/quick/pricing/)) | The IR's contingency becomes primary. Amazon Quick used for screenshots only | Design change, justified on cost |
| Public IPv4 billing corrected | Every public IPv4 address bills $0.005 per hour, in use or idle, since February 2024 ([AWS News Blog](https://aws.amazon.com/blogs/aws/new-aws-public-ipv4-address-charge-public-ip-insights/)) | Test instances launch with no public IP. Scanner logic unchanged | Correct the Section 2.1.8 prose |
| Cost Anomaly Detection moved to Phase 1 | New monitors take 24 hours, and new services need 10 days of history ([AWS docs](https://docs.aws.amazon.com/cost-management/latest/userguide/manage-ad.html)) | Monitor created in week 1 | Already stated in Section 4.2.1 |
| AWS Config scoped to four resource types | Each configuration item costs $0.003 with continuous recording ([AWS pricing](https://aws.amazon.com/config/pricing/)) | Recorder limited to the types the scanners use | Cost controls paragraph |
| Slack at the end of Phase 3 | Email comes first, but R11 and Objective 1.4.2 need instant messaging | One notifier Lambda and one secret, behind EnableSlack | Meets R11. Ticketing stays future work |
| SAM from Phase 1 | Building by console and rewriting in CloudFormation later doubles the work | Phase 4 finalises and validates the templates | Update Section 3.1.3 |
| Destructive actions gated in ACTIVE | R3 and Table 2 require approval for delete and release. Section 1.5.1.4 says ACTIVE deletes | AllowAutoDestructive parameter, default false | Correct Section 1.5.1.4 to match R3 |
| Two stacks instead of one template | Buckets holding audit records, account-wide items and email subscriptions can't be deleted and redeployed cleanly | finops-foundation is deployed once. finops-framework is the part M4 deletes and redeploys. One script, deploy.sh, deploys both in order | R10 met as one command plus a one-time email confirmation for each new foundation stack, which SNS requires. Explain the split in the implementation chapter |

## Global conventions

Every phase follows the same stack, naming, tagging, runtime and safety rules, so resources stay traceable to the project and the framework can be torn down and rebuilt without losing its history.

| Item | Setting |
| --- | --- |
| Account | Sign up for AWS (advanced), Paid plan, Basic support |
| Home region | ap-southeast-1. Billing, Cost Explorer and Cost Anomaly Detection APIs are called through us-east-1 |
| Second region | us-east-1, for scenario S6 and the M4 clean-deploy test |
| Stack finops-foundation | Deployed once, never deleted. Holds data and account-wide items: audit and reports buckets, CloudFront, SNS topics and subscriptions, state table, secrets, CloudTrail, Config, anomaly monitor and budget. Data resources carry DeletionPolicy Retain |
| Stack finops-framework | Everything that runs: IAM roles, layer, Lambdas, schedules, approvals table, function URL, alarms. Reads foundation outputs through Fn::ImportValue. Safe to delete and redeploy |
| Scripts | deploy.sh deploys the foundation, then the framework (R10). teardown-scenarios.sh deletes the scenario stacks in ap-southeast-1 and us-east-1, then every snapshot tagged finops-test=true in both regions. teardown-test-region.sh removes a test-region deployment completely and refuses to run in ap-southeast-1. deploy.sh never deletes anything |
| Secret values | The Slack URL reaches deploy.sh only through the SLACK\_WEBHOOK\_URL environment variable. If it is unset, deploy.sh passes back the value already in the secret. samconfig.toml, which goes into Git, holds no secret values |
| Email subscriptions | Every SNS email subscription is confirmed with aws sns confirm-subscription --authenticate-on-unsubscribe true, using the token from the confirmation email, never by clicking the link |
| Naming | finops-component, with the region in anything region-scoped, for example finops-audit-accountId-ap-southeast-1. IAM role names left to CloudFormation, since IAM is global |
| Account-wide switch | CreateAccountWide = true in the home region only. It controls the budget, CloudTrail trail and anomaly monitor, which exist once per account |
| Framework tags | Project=finops-framework and finops-managed=true on every framework resource |
| Control tags | finops-exclude=true exempts a resource. finops-test=true marks scenario resources and every snapshot the remediator makes from them |
| Required cost tag | CostCenter, the tag-enforcement target, default value unassigned. Scenario resources carry CostCenter=finops-scenarios unless they are S5 targets |
| Price data | Static price table in finops-common for ap-southeast-1 and us-east-1, with its date recorded. Used by scanners, reporter and the recovery rate |
| State writes | Every write to finops-resource-state is conditional. A new record uses PutItem with attribute\_not\_exists(resource\_arn). Every other write is UpdateItem conditioned on the status the writer just read. A failed condition means another function moved the record first: it is logged as skipped, not raised as an error |
| Lambda runtime | Python 3.12, arm64, shared Lambda Layer finops-common. No reserved concurrency |
| Log retention | 30 days on every framework log group |
| Remediation mode | Mode = DRY\_RUN (default, R1), APPROVAL or ACTIVE. Every mode sends finding alerts |
| Destructive opt-in | AllowAutoDestructive = false (default). Only true lets ACTIVE delete EBS volumes and release EIPs without approval. RDS deletion always needs approval |
| Safety profile | SafetyProfile = LAB (build default): destructive actions only on finops-test=true resources. PRODUCTION (R6): the remediator role gets no delete or release permission, so only stop and tag can run. FULL: any resource not excluded |
| Timing profile | Profile = TEST uses hour-scale windows so tests finish in one session. STANDARD uses the real windows below |
| Per-type thresholds (R5) | STANDARD values: Ec2ObservationHours 168, RdsObservationHours 168, RdsRecheckHours 24, CpuThreshold 5%, EbsGraceDays 14, EipGraceDays 7, RdsEscalateAfterStops 3. TEST sets every hour value to 1 |
| Repository | Git repo finops-framework holding foundation.yaml, template.yaml, deploy.sh, teardown-scenarios.sh, teardown-test-region.sh, src/, layers/common/, tests/, scenarios/template.yaml and samconfig.toml |
| Local toolchain | AWS CLI v2, latest AWS SAM CLI with its version recorded in the design document, Python 3.12, pytest, moto, VS Code with AWS Toolkit, Git |

### Scanner results

For each resource it checks, a scanner returns one of three results, and only a clean result can clear a finding. The EC2 and RDS scanners read the resource's state before they look at any metric.

| Result | When | Effect on a DETECTED record |
| --- | --- | --- |
| MATCH | The waste condition holds | last\_seen and consecutive\_hits updated |
| CLEAR | The condition is gone, in a region whose scan finished without error. This includes an instance that is stopped or terminated, or a resource that no longer exists | Becomes RESOLVED, consecutive\_hits reset to 0 |
| UNKNOWN | The region's API call failed or timed out, or a running instance has missing metric data | No change. Logged as a scan warning |

Clear-down only ever touches DETECTED records. Once the framework stops an instance, the record is REMEDIATED, so the stopped state can't resolve it. An instance someone else stopped does resolve, because its compute charge has really ended.

### Finding status lifecycle

Every record in finops-resource-state moves only along the transitions below. The sweep runs as the first step of every scheduled remediator run. Three transitions also clear alerted\_at, so a finding that comes back is alerted again.

| From | To | Set by | Condition |
| --- | --- | --- | --- |
| (none) | DETECTED | Scanner | First MATCH |
| (none) or DETECTED | EXCLUDED | Scanner | Resource tagged finops-exclude=true |
| EXCLUDED | DETECTED | Scanner | Tag removed and still MATCH. Clears alerted\_at |
| DETECTED | RESOLVED | Scanner | CLEAR |
| RESOLVED | DETECTED | Scanner | MATCH again. first\_seen restarts. Clears alerted\_at |
| DETECTED | IN\_PROGRESS | Remediator | Threshold or grace passed, rejected\_until absent or past. Sets claimed\_at |
| IN\_PROGRESS | RESOLVED | Remediator | Live re-check gives CLEAR |
| IN\_PROGRESS | DETECTED | Remediator | Live re-check gives UNKNOWN. No action taken, logged |
| IN\_PROGRESS | PENDING\_APPROVAL | Remediator | Action needs approval. Token sent. The same write sets approval\_token and approval\_expires\_at = now + 72 hours |
| IN\_PROGRESS | SNAPSHOT\_PENDING | Remediator | EBS snapshot started, snapshot\_id stored |
| IN\_PROGRESS | REMEDIATED | Remediator | Stop, tag, release or RDS delete completed |
| IN\_PROGRESS | FAILED | Remediator | Action errored. failure\_count + 1, alert sent |
| IN\_PROGRESS | DETECTED | Sweep | claimed\_at older than 15 minutes (lease expired, for example after a timeout) |
| PENDING\_APPROVAL | IN\_PROGRESS | Remediator, from the handler | Valid Approve POST before approval\_expires\_at |
| PENDING\_APPROVAL | REJECTED | Remediator, from the handler | Valid Reject POST. rejected\_until = now + that type's grace period |
| PENDING\_APPROVAL | DETECTED | Sweep | approval\_expires\_at passed, or GetItem on approval\_token finds nothing in finops-approvals (for example after M4 redeploys the framework). Clears approval\_token |
| REJECTED | DETECTED | Sweep | rejected\_until passed |
| SNAPSHOT\_PENDING | REMEDIATED | Remediator | Claimed by refreshing claimed\_at. Snapshot completed, volume still unattached, volume deleted |
| SNAPSHOT\_PENDING | RESOLVED | Remediator | Snapshot completed but the volume was reattached. Snapshot kept |
| SNAPSHOT\_PENDING | FAILED | Remediator | Snapshot ended in error |
| REMEDIATED | DETECTED | Scanner | An instance the framework stopped is running or available again and still idle over RdsRecheckHours (RDS) or Ec2ObservationHours (EC2). For RDS, stop\_cycles + 1. Clears alerted\_at |
| REMEDIATED | RESOLVED | Scanner | An instance the framework stopped is running again and busy |
| FAILED | DETECTED | Scanner | MATCH again and failure\_count is 1. One retry only |
| FAILED | (held) | n/a | failure\_count reaches 2. Stays FAILED until reset by hand, with an alert |

When an RDS record re-enters DETECTED with stop\_cycles at or above RdsEscalateAfterStops, the remediator plans snapshot-and-delete through approval instead of another stop.

## Cost control plan

Estimated total spend is about $20 to $25 across the 16 weeks, about a fifth of the $100 starting credit, as long as scenario resources and their snapshots are torn down after every test session. The biggest single risk is still forgetting to cancel Amazon Quick, which would cost about $290 in its first month. Figures are approximate Singapore on-demand rates and get checked in the AWS Pricing Calculator during Phase 1.

| Item | Assumption | Approx. cost (USD) |
| --- | --- | --- |
| Framework services: Lambda, DynamoDB, SNS, S3, EventBridge, CloudFront, one CloudTrail trail | Within always-free monthly volumes. The us-east-1 test stack creates no second trail | under 1 |
| Secrets Manager | Signing key for about 4 months, Slack secret for about 6 weeks, at $0.40 per secret per month | 2.20 |
| AWS Config | 4 recorded types, low churn, 3 managed rules | 1 to 2 |
| Cost Explorer API | Weekly reporter plus manual queries, about 50 calls | 0.50 |
| CloudWatch metric reads | Scanner and remediator re-check GetMetricData calls | under 0.50 |
| Test EC2, two t3.micro | About 150 hours each, standard CPU credits, no public IP | 4 |
| Compute Optimizer long run | S1 and S1n kept up until both recommendations appear, capped at 56 hours, with their root volumes | about 1.70 |
| EBS root volumes, test volumes, snapshots | About 20 GB-months, including the S6 volume in us-east-1 | 2 |
| Unassociated Elastic IP tests | About 100 hours | 0.50 |
| Test RDS db.t4g.micro with 20 GB | About 96 hours including the escalation test, deleted between sessions. S5 reuses it | 4 |
| RDS final snapshots from S4e | About $2 per month each if left. Deleted the same day by teardown-scenarios.sh | under 0.50 |
| Route 53 private hosted zone (S3n) | Deleted within 12 hours of creation | under 0.50 |
| Local NVMe test, c5d.large (S8d) | Under 1 hour | under 0.50 |
| Anomaly spike test (S9) | One larger instance for about 24 hours | 3 |
| us-east-1 clean-deploy test (M4) | Both stacks for one day, then removed with teardown-test-region.sh, including the retained secret | under 0.50 |
| Amazon Quick | Enterprise trial, cancelled within 5 days | 0 |
| Total |  | about 20 to 25 |

Guardrails, all set in Phase 1:

- AWS Budget finops-dev-monthly at $10 per month, set to exclude credits so it tracks real usage. Email alerts at 50%, 80% and 100% actual, and 100% forecast.
- Credit balance checked every Monday in Billing, Credits.
- teardown-scenarios.sh run at the end of every test session. It deletes the scenario stacks in both regions and every snapshot tagged finops-test=true. Snapshot IDs needed as evidence are copied into the results table first.
- RDS test instances deleted between sessions, not stopped. A stopped instance still bills storage and restarts itself after 7 days.
- Test EC2 instances launch with no public IP and standard CPU credits.
- NAT Gateway and load balancer tests run only as stretch work, for a few hours at most.
- Amazon Quick trial started only in W14 once dashboard data exists. Screenshots taken within 3 days, subscription cancelled by day 5, with a calendar reminder.
- The framework watches its own account, so any forgotten test resource gets flagged by its own scanners.

## Phase 1: Environment, governance and IAM (W1 to W3)

Phase 1 secures the account, starts billing data flowing on day one, and starts the Cost Anomaly Detection warm-up clock. It deploys both stacks for the first time, writes the design document that every later phase builds on, and proves every function role refuses what it should. That closes Objective 1 as Section 3.1.3 describes.

| Resource | Name | Where | Configuration |
| --- | --- | --- | --- |
| Root user | n/a | Console | MFA on, no access keys, unused after setup |
| IAM Identity Center | admin permission set | Console | Daily console and CLI login through aws configure sso, so no long-lived access keys exist |
| Cost Explorer | n/a | Console | Enabled on day 1. Data takes about 24 hours to appear |
| Cost allocation tags | Project, CostCenter | Console | Activated in Billing on day 1. They apply only going forward |
| AWS Compute Optimizer | account opt-in | Console | Opt-in only. EC2 recommendations need at least 30 hours of metrics in the past 14 days |
| Lambda concurrency quota | Concurrent executions | Console, Service Quotas | Increase requested as headroom. Nothing in the design depends on it |
| Existing anomaly monitor | n/a | Console | Check Cost Anomaly Detection on day 1. If a default monitor already exists, copy its ARN into ExistingMonitorArn and set CreateAnomalyMonitor=false |
| AWS Budget | finops-dev-monthly | Foundation, if CreateAccountWide | $10 monthly, credits excluded, email alerts at 50, 80 and 100 percent actual and 100 percent forecast |
| SNS topic | finops-alerts | Foundation | Email subscription to your address, confirmed with --authenticate-on-unsubscribe true. Lives in the foundation so it never needs re-confirming |
| SNS topic | finops-anomaly-raw | Foundation | Access policy lets costalerts.amazonaws.com publish. Server-side encryption off: a customer managed KMS key granting costalerts.amazonaws.com would work, but costs $1 per month for alerts that hold no secrets |
| Anomaly monitor | finops-services-monitor | Foundation, if CreateAnomalyMonitor | AWS-services monitor |
| Anomaly subscription | finops-anomaly-sub | Foundation, if CreateAccountWide | IMMEDIATE frequency, absolute threshold $1, target finops-anomaly-raw. Monitor is the new one or ExistingMonitorArn |
| S3 bucket | finops-audit-accountId-region | Foundation, Retain | Block Public Access on, SSE-S3, versioning on. Prefixes cloudtrail/, config/, remediation-audit/. Policy lets CloudTrail and Config write, and denies deletes under remediation-audit/ when ProtectAuditRecords=true (default) |
| CloudTrail | finops-trail | Foundation, if CreateAccountWide | Management events, multi-region, delivered to the audit bucket. Only one trail ever exists, so it stays free |
| AWS Config recorder | default recorder | Foundation, if CreateConfigRecorder | Continuous recording of AWS::EC2::Instance, AWS::EC2::Volume, AWS::EC2::EIP and AWS::RDS::DBInstance only. Delivery to config/ |
| AWS Config rules | ec2-volume-inuse-check, eip-attached, required-tags | Foundation, if CreateConfigRecorder | Managed rules. required-tags checks for CostCenter |
| Secret | finops/approval-signing-key | Foundation, Retain | GenerateSecretString, 64 characters. Never edited after creation, so outstanding approval links stay valid |
| IAM roles | one per function | Framework | Every role from the IAM matrix, names generated by CloudFormation and published as stack outputs. Each trusts lambda.amazonaws.com only |
| Design document | n/a | Repository | Thresholds, observation windows, per-type grace periods, the DynamoDB key schema, the conditional-write rule, the scanner results and the full status transition table from Global conventions, the IAM matrix, the static price table with its date, and the SAM CLI version |

The least-privilege test runs every role through the IAM policy simulator (aws iam simulate-principal-policy) with a list of calls that must be allowed and a list that must be denied. The simulator doesn't read real tags, so each tag case is passed with --context-entries (for example aws:ResourceTag/finops-exclude=true). The matrix runs twice: once with SafetyProfile=LAB, then again after redeploying with PRODUCTION. Both results tables go into the final report as evidence for Objective 1.

| Role | Must be denied |
| --- | --- |
| Scanner roles | ec2:StopInstances, ec2:DeleteVolume, ec2:ReleaseAddress, rds:StopDBInstance, any write outside its own state records |
| Remediator | ec2:TerminateInstances. Any action with finops-exclude=true in context. Under LAB, ec2:DeleteVolume without finops-test=true in context. Under PRODUCTION, ec2:DeleteVolume, ec2:ReleaseAddress and rds:DeleteDBInstance in every case |
| Approval handler | Any ec2 or rds action, and any write to finops-resource-state. It can only read and update its token table, read the signing key, and invoke the remediator |
| Anomaly processor, reporter, Slack notifier | Any ec2 or rds write action |

Exit check, milestone M1:

- Budget exists with its alert recipients set
- Every SNS email subscription confirmed through the CLI, and get-subscription-attributes shows ConfirmationWasAuthenticated=true. Any showing false is deleted and subscribed again. If it keeps coming back false, your mail provider is clicking the link first: use an address it doesn't scan
- Anomaly monitor shows Active, and the subscription points at the right monitor
- Config rules returning evaluations
- CloudTrail log files landing in the audit bucket
- The signing-key secret exists with a generated value
- Every deny case returns implicitDeny or explicitDeny, and every allow case returns allowed, under both LAB and PRODUCTION
- Design document committed, including the transition table and the conditional-write rule
- ./deploy.sh succeeds from a clean checkout, and samconfig.toml holds no secret values
- Pricing Calculator estimate recorded against the cost table

## Phase 2: State store and core scanners (W4 to W7)

Phase 2 builds detection only, and no scanner holds a single write permission on any resource. All five functions loop over every enabled region, which closes the region gap from Section 4.2.1. Each one clears its own findings only when it is sure the condition has gone, and every write it makes is conditional.

| Resource | Name | Where | Configuration |
| --- | --- | --- | --- |
| DynamoDB table | finops-resource-state | Foundation, Retain | On-demand. Partition key resource\_arn. Attributes resource\_type, region, waste\_type, first\_seen, last\_seen, consecutive\_hits, status, est\_daily\_cost\_usd, alerted\_at, claimed\_at, approval\_token, approval\_expires\_at, rejected\_until, failure\_count, action\_taken, snapshot\_id, stop\_cycles, restarted\_at, storage\_class (ebs, local-nvme or instance-store) and dns\_referenced. GSI status-index with partition key status and sort key last\_seen. Kept in the foundation so M4 keeps the history |
| Lambda Layer | finops-common | Framework | Region iterator that reports which regions scanned cleanly, state-store helpers that enforce the transition table and the conditional-write rule, the static price table, structured logger |
| Lambda | finops-scanner-ec2 | Framework | Reads instance state first. Stopped, terminated or missing gives CLEAR. For a running instance: average CPUUtilization below CpuThreshold over Ec2ObservationHours gives MATCH, and missing metric data gives UNKNOWN. Reads RootDeviceType, then DescribeInstanceTypes to see whether the type carries local NVMe storage. Sets storage\_class. Records finops-exclude=true resources as EXCLUDED |
| Lambda | finops-scanner-ebs | Framework | DescribeVolumes filtered to status available in every region. In the home region, cross-checks the ec2-volume-inuse-check result as evidence |
| Lambda | finops-scanner-eip | Framework | DescribeAddresses with no AssociationId, every region. Then lists Route 53 hosted zones and their A records. Any record pointing at the address sets dns\_referenced=true |
| Lambda | finops-scanner-rds | Framework | Reads instance status first. Stopped or deleted gives CLEAR for a DETECTED record. For an available instance: maximum DatabaseConnections of 0 and CPU under threshold over RdsObservationHours gives MATCH. When an instance the framework stopped is available again, the scanner sets restarted\_at and judges it over RdsRecheckHours only. Still idle moves it from REMEDIATED back to DETECTED with stop\_cycles + 1, whether AWS restarted it after 7 days or someone started it |
| Lambda | finops-scanner-tags | Framework | Finds EC2 instances, EBS volumes, Elastic IPs and RDS instances missing CostCenter (R8). Uses each service's own Describe call, so resources that never had a tag are still found |
| IAM roles | from Phase 1 | Framework | Read-only. Only the needed Describe calls, plus config:GetComplianceDetailsByConfigRule for the EBS scanner and route53:ListHostedZones and ListResourceRecordSets for the EIP scanner. cloudwatch:GetMetricData, dynamodb:GetItem, PutItem (new records only), UpdateItem and Query on the state table, and writes to its own log group |
| Log groups | /aws/lambda/finops-scanner-\* | Framework | 30-day retention |
| Unit tests | tests/ | Repository | pytest with moto, no live AWS calls. A positive and a negative case for every scanner, plus: a clear-down case, an instance stopped outside the framework that ends RESOLVED, a failed-region case that must leave records untouched, a running instance with missing metrics that gives UNKNOWN, a lost conditional write that is skipped without error, an RDS restart judged over RdsRecheckHours, and an instance-store root instance, since those families are hard to launch live |

Scanner settings are 256 MB memory and a 120-second timeout to cover the multi-region loop. Each run returns MATCH, CLEAR or UNKNOWN for every resource and moves records only along the transitions in Global conventions. Scanners never act on what they find.

Exit check, milestone M2:

- All unit tests pass
- In the TEST profile, an idle t3.micro, a loose 1 GiB volume and an unassociated Elastic IP are all detected
- A busy t3.micro is not detected
- Attaching the loose volume turns its record RESOLVED on the next run
- Stopping the idle t3.micro by hand turns its record RESOLVED on the next run
- With us-east-1 blocked for one run (by a deny statement on a test copy of the role), its records stay unchanged
- A loose volume in us-east-1 is detected from the home-region function
- An Elastic IP with a matching Route 53 A record is flagged dns\_referenced=true
- A resource tagged finops-exclude=true is recorded as EXCLUDED

## Phase 3: Scheduling, alerting, remediation and the approval gate (W8 to W11)

Phase 3 is where the framework starts acting, so DRY\_RUN is built and signed off first, then APPROVAL, then ACTIVE. From DRY\_RUN onward every confirmed finding reaches your inbox once each time it appears. The remediator re-checks each resource just before it acts, does nothing when the re-check is unsure, and no record can get stuck in a status.

| Resource | Name | Where | Configuration |
| --- | --- | --- | --- |
| EventBridge Scheduler | finops-scan-ec2, -ebs, -eip, -rds, -tags | Framework | Timezone Asia/Kuala\_Lumpur. STANDARD daily at 01:00, TEST hourly at minute 0 |
| EventBridge Scheduler | finops-remediate | Framework | STANDARD daily at 01:30, TEST hourly at minute 15, so it always runs after the scanners |
| SNS topic | finops-approvals | Foundation | Approver email subscription only, confirmed with --authenticate-on-unsubscribe true. Approval links never go to Slack |
| Lambda | finops-anomaly-processor | Framework | Subscribed to finops-anomaly-raw. Turns each anomaly into service, region, root cause and dollar impact, writes it to anomalies/year=/month=/day=/ in the reports bucket, and republishes it to finops-alerts. Both detection tracks meet here |
| Lambda | finops-remediator | Framework | A scheduled run does the six steps below. A run triggered by the approval handler handles that one resource only and skips the digest. Timeout 300 seconds, no reserved concurrency |
| Lambda | finops-approval-handler | Framework | Function URL with auth NONE, declared through SAM FunctionUrlConfig. A GET only shows a confirmation page. The Approve or Reject button sends a POST. The handler checks it, then invokes the remediator asynchronously (InvocationType=Event) with the decision and replies at once. It never writes the state table itself |
| DynamoDB table | finops-approvals | Framework | Partition key token. Attributes resource\_arn, action, expires\_at (72 hours ahead) and used. The handler compares expires\_at with the current time itself. TTL on expires\_at is housekeeping only. Losing this table in M4 is safe, because the sweep resets any record whose approval\_token is gone |
| Secret | finops/approval-signing-key | Foundation | HMAC key for approval tokens. Read by the remediator to sign and by the handler to verify |
| S3 prefix | remediation-audit/ in the audit bucket | Foundation | One JSON record per decision with resource, mode, safety profile, action, actor, live re-check result, before and after state, snapshot ID and timestamp (R9) |
| S3 prefix | findings/year=/month=/day=/ in the reports bucket | Foundation | One JSON Lines file per scheduled run, written by the remediator. One line per finding touched: resource, waste type, region, status before and after, action, mode, estimated monthly cost and estimated monthly saving (Section 1.5.1.5) |
| CloudWatch alarms | finops-remediator-errors, finops-scanners-errors | Framework | Lambda Errors above 0 sends to finops-alerts. Skipped conditional writes don't count as errors. Stays within the 10 free alarms |
| Secret (W11) | finops/slack-webhook | Foundation, if EnableSlack | Value from the SlackWebhookUrl NoEcho parameter. deploy.sh fills it from SLACK\_WEBHOOK\_URL, or passes back the current value when that variable is unset. A CloudFormation Rule rejects an empty value when EnableSlack=true. Separate from the signing key, so changing it never invalidates approval links |
| Lambda (W11) | finops-slack-notifier | Framework, if EnableSlack | Subscribed to finops-alerts. Reads finops/slack-webhook and posts each alert to Slack (R11) |

A scheduled remediator run, step by step:

1. **Sweep.** Return to DETECTED any claim older than 15 minutes and any rejection past rejected\_until. For each PENDING\_APPROVAL record, reset it if approval\_expires\_at has passed or if GetItem on its approval\_token finds nothing in finops-approvals.
2. **Alert.** Query DETECTED records past their threshold with no alerted\_at. For each one, set alerted\_at with a conditional write that succeeds only if it is still empty, and include only the records it won. Email one digest to finops-alerts listing resource ID, waste type, region, estimated monthly cost, mode and the action that would follow. This runs in every mode, DRY\_RUN included.
3. **Claim.** For each record due under the current mode, move it to IN\_PROGRESS with a conditional write and set claimed\_at.
4. **Re-check, then act.** Read live state with the same three results the scanners use. The volume must still be available, the address still unassociated with no DNS match, the instance still idle over its window (RdsRecheckHours for an RDS instance after a restart). CLEAR marks the record RESOLVED. UNKNOWN returns it to DETECTED with no action. MATCH lets the action go ahead, or sends an approval request: the token goes into finops-approvals, and the same state-table write sets PENDING\_APPROVAL, approval\_token and approval\_expires\_at.
5. **Finish deletes.** For each SNAPSHOT\_PENDING record, refresh claimed\_at with a conditional write, then check the snapshot. Once it shows completed and the volume is still unattached, delete the volume and mark it REMEDIATED.
6. **Record.** Write the run's findings file to findings/ and one audit record per action to remediation-audit/.

The approval handler validates every request before it does anything. On a POST it checks the HMAC, confirms expires\_at is still in the future, then flips used from false to true with a conditional write. A second click on the same link, a late click and a GET from an email security scanner all change nothing. An approval or rejection then reaches the state table only through the remediator.

Snapshots the remediator makes copy the source resource's tags, except any whose key starts with aws:. CloudFormation adds aws:cloudformation:\* tags to every stack resource, and EC2 rejects that prefix, which would fail the whole CreateSnapshot call. EBS snapshots get the filtered tags through TagSpecifications on CreateSnapshot. RDS final snapshots get them because every scenario database has CopyTagsToSnapshot=true, which handles the prefix itself. Scenario snapshots therefore carry finops-test=true, and teardown-scenarios.sh can find them.

The remediator role, every permission named:

| Group | Permissions |
| --- | --- |
| Write actions | ec2:StopInstances, ec2:CreateSnapshot, ec2:DeleteVolume, ec2:ReleaseAddress, ec2:CreateTags, rds:StopDBInstance, rds:CreateDBSnapshot, rds:DeleteDBInstance, rds:AddTagsToResource |
| Live re-check | ec2:DescribeInstances, ec2:DescribeInstanceTypes, ec2:DescribeVolumes, ec2:DescribeSnapshots, ec2:DescribeAddresses, rds:DescribeDBInstances, rds:DescribeDBSnapshots, cloudwatch:GetMetricData, route53:ListHostedZones, route53:ListResourceRecordSets |
| Framework data | dynamodb:GetItem, UpdateItem and Query on the state table and status-index. dynamodb:GetItem and PutItem on finops-approvals. s3:PutObject on remediation-audit/\* in the audit bucket and findings/\* in the reports bucket. sns:Publish on finops-alerts and finops-approvals. secretsmanager:GetSecretValue on finops/approval-signing-key |
| Guards | Explicit deny on every write action for resources tagged finops-exclude=true. LAB allows deletes and releases only on finops-test=true. PRODUCTION leaves them out of the role entirely |

The anomaly processor gets s3:PutObject on anomalies/\* only. The Slack notifier gets secretsmanager:GetSecretValue on finops/slack-webhook only.

| Waste condition | DRY\_RUN | APPROVAL | ACTIVE (AllowAutoDestructive=false) |
| --- | --- | --- | --- |
| Idle EC2, EBS-backed | Alert | Alert, then stop after approval | Alert, then stop after the observation window |
| Idle EC2, EBS-backed with local NVMe (d types) | Alert | Alert, then stop after approval. The request warns that local data is lost | Same as APPROVAL, never automatic |
| Idle EC2, instance-store root | Alert | Alert | Alert only, never terminated. Hard-coded |
| Unattached EBS volume | Alert | Alert, then snapshot after approval once EbsGraceDays has passed. Delete on a later run once the snapshot completes | Same as APPROVAL. Automatic only if AllowAutoDestructive=true |
| Unassociated Elastic IP | Alert | Alert, then release after approval once EipGraceDays has passed. Alert only if dns\_referenced=true | Same as APPROVAL. Automatic only if AllowAutoDestructive=true and no DNS match |
| Idle RDS instance | Alert | Alert, then stop after approval. Re-stop after a restart | Alert, then stop, and stop again after each restart |
| RDS idle for RdsEscalateAfterStops cycles | Alert | Snapshot-and-delete request through approval. Alert only under PRODUCTION | Same as APPROVAL. Deletion keeps a final snapshot |
| Missing CostCenter tag | Alert | Alert, then tag immediately | Alert, then tag immediately |

Under SafetyProfile=PRODUCTION, every delete and release row becomes alert only, whatever the mode, because the role can't perform them. An external DNS provider outside the account can't be checked from Route 53. That gap is why EIP release stays behind approval by default.

Exit check, milestone M3:

- A DRY\_RUN finding reaches the email digest, and the same finding is not alerted again on the next run
- A volume that is reattached, resolved and then detached again appears in a new digest
- Invoking the remediator twice at once sends each finding only once
- Each mode demonstrated on scenario resources
- An approval link that times out leaves the resource untouched, and the next sweep returns the record to DETECTED
- Deleting a token from finops-approvals by hand returns its record to DETECTED on the next sweep
- A record left IN\_PROGRESS by a forced timeout returns to DETECTED after 15 minutes
- A re-check that returns UNKNOWN (metrics withheld in a unit test) leaves the resource untouched and the record DETECTED
- Rejecting a request sets REJECTED, and no new request arrives until rejected\_until passes
- Opening an approval link with a plain GET (for example with curl) changes nothing
- Clicking Approve twice on the same link acts once, and the second click is refused
- Attaching a volume after its approval request, then approving, ends with the record RESOLVED and no delete
- The volume is deleted only after its snapshot shows completed, and the snapshot carries finops-test=true and no aws: keys
- ACTIVE with AllowAutoDestructive=false still sends an approval request for the loose volume and the Elastic IP
- Under SafetyProfile=PRODUCTION, the loose volume and the RDS escalation both end as alert-only, and the audit record shows no delete attempt
- A finops-exclude=true resource is never touched, even in ACTIVE
- The RDS escalation request arrives after a manual start-db-instance with RdsEscalateAfterStops=1, and approving it leaves a final snapshot tagged finops-test=true
- The approval handler's resource policy shows both lambda:InvokeFunctionUrl and lambda:InvokeFunction
- Every action appears in remediation-audit/ and in CloudTrail, and each scheduled run leaves a file under findings/
- An anomaly from the monitor reaches the alert email in normalised form and lands under anomalies/
- With EnableSlack=true, the same alert reaches the Slack channel, approval links still work after the Slack secret is set, and a redeploy from a new terminal leaves the secret unchanged

## Phase 4: Reporting, dashboard and packaging (W12 to W14)

Phase 4 makes the savings visible and proves the framework stack can be deleted and redeployed with one command (R10), while the foundation keeps every record. Both stacks have grown since Phase 1, so packaging here means finalising parameters and testing teardown.

| Resource | Name | Where | Configuration |
| --- | --- | --- | --- |
| S3 bucket | finops-reports-accountId-region | Foundation, Retain | Block Public Access on, SSE-S3, versioning on, noncurrent versions expire after 30 days. Prefixes findings/year=/month=/day=/ (remediator), anomalies/year=/month=/day=/ (anomaly processor), costs/ and dashboard/ (reporter) |
| CloudFront distribution | finops-dashboard | Foundation, if CreateDashboard | Origin Access Control to the private reports bucket. Default behaviour uses the CachingOptimized managed policy. A second behaviour for dashboard/data.json uses CachingDisabled, so the page always shows the latest figures. A stable HTTPS URL for the viva with no public bucket |
| Lambda | finops-reporter | Framework | Scheduled Monday 02:00. One Cost Explorer GetCostAndUsage call, daily and grouped by service, saved to costs/. Adds up savings from the state table. Writes dashboard/data.json and emails a weekly summary to finops-alerts |
| Static page | dashboard/index.html | Reports bucket | Chart.js charts for spend trend, waste by category, cumulative savings, recovery rate and anomaly history, all read from data.json |
| Amazon Quick | Enterprise trial | Console | Started in W14 once findings/ holds real records. Reads findings/ and anomalies/. Screenshots within 3 days, subscription cancelled by day 5 |
| Foundation template | foundation.yaml | Repository | Parameters AlertEmail, ApproverEmail, EnableSlack, SlackWebhookUrl (NoEcho), CreateAccountWide, CreateAnomalyMonitor, ExistingMonitorArn, CreateConfigRecorder, CreateDashboard and ProtectAuditRecords. A Rules section rejects an empty SlackWebhookUrl when EnableSlack=true. Exports bucket names, topic ARNs, table name, secret ARNs and distribution ID |
| Framework template | template.yaml | Repository | Parameters Mode, Profile, SafetyProfile, AllowAutoDestructive, CpuThreshold, Ec2ObservationHours, RdsObservationHours, RdsRecheckHours, EbsGraceDays, EipGraceDays, RdsEscalateAfterStops, EnableSlack, ScanRegions and FoundationStackName |
| Scenario template | scenarios/template.yaml | Repository | Every scenario and negative control from Phase 5, tagged finops-test=true, with CostCenter=finops-scenarios on everything except the S5 targets. Every instance has standard CPU credits, its root volume declared in BlockDeviceMappings, and PropagateTagsToVolumeOnCreation: true. The database has CopyTagsToSnapshot: true. A ScenarioSet parameter picks what to create: ALL in ap-southeast-1, S6\_ONLY in us-east-1, because a stack only creates resources in its own region. Removed with teardown-scenarios.sh |

The us-east-1 clean-deploy test runs ./deploy.sh into us-east-1 with CreateAccountWide=false, CreateConfigRecorder=false, CreateDashboard=false, ProtectAuditRecords=false, Mode=DRY\_RUN and ScanRegions=us-east-1. The test stack therefore can't act on anything, and only looks at its own region. Its scanners and remediator are invoked by hand once rather than waiting for the schedule. No second trail, budget, monitor or distribution is created, and every name differs from the home region's. Its new SNS topics need their email subscriptions confirmed once, which is the only manual step.

Afterwards, teardown-test-region.sh us-east-1 removes it completely. It deletes the framework stack, then the foundation stack, then the resources Retain kept behind: both buckets (every object version first), the state table, and the signing-key secret with --force-delete-without-recovery. It refuses to run against ap-southeast-1.

Stretch scanners (NAT Gateway, load balancer, orphaned snapshot, unattached network interface and log-group retention) join only if Phases 2 and 3 closed early. With Phase 4 at three weeks, plan on them staying deferred.

Exit check, milestone M4:

- sam delete of finops-framework, then ./deploy.sh, restores the full framework with no console steps
- After the redeploy, finding history, audit records and email subscriptions are all still there. Any approvals outstanding before the delete return to DETECTED on the first scheduled run, because their tokens are gone
- The us-east-1 clean-deploy test succeeds in DRY\_RUN, creates no account-wide duplicates, and records nothing outside us-east-1
- After teardown-test-region.sh, no finops resources, stacks, buckets, tables or secrets remain in us-east-1 apart from scenario resources
- The scenario template deploys with ScenarioSet=ALL in ap-southeast-1 and ScenarioSet=S6\_ONLY in us-east-1, and teardown-scenarios.sh removes both
- Dashboard loads through CloudFront, the bucket stays private, and a new data.json shows on the next page load
- Weekly summary email received, with figures matching data.json
- Amazon Quick subscription confirmed cancelled in the console

## Phase 5: Evaluation and final submission (W14 to W16)

Phase 5 runs the scenario set below and scores every scanner against a ground-truth label for each resource and waste type, root volumes included, so a resource that trips two scanners is scored twice. Each session deploys the scenario stack in ap-southeast-1 (ScenarioSet=ALL) and in us-east-1 (ScenarioSet=S6\_ONLY), runs in the TEST profile, records results, then runs teardown-scenarios.sh.

| ID | Resource and setup | Expected findings | Expected outcome |
| --- | --- | --- | --- |
| S1 | t3.micro, idle, standard credits, no public IP, no CostCenter | ec2-idle, untagged | Stopped in ACTIVE. Tagged under S5 |
| S1r | Root volume of S1, tags propagated from S1 | untagged | Tagged under S5 |
| S1n | t3.micro, standard credits, cron load at about 8 to 10% CPU, with the S2n volume attached | none | Not detected |
| S2 | Unattached 1 GiB gp3 volume | ebs-unattached | Snapshot, then delete after approval and snapshot completion |
| S2n | 1 GiB gp3 volume attached to S1n | none | Not detected |
| S3 | Unassociated Elastic IP | eip-unassociated | Released after approval |
| S3n | Unassociated Elastic IP with an A record in a test Route 53 private hosted zone, associated with the default VPC | eip-unassociated, dns\_referenced | Never released. Zone deleted within 12 hours |
| S4 | db.t4g.micro RDS, idle, no CostCenter, CopyTagsToSnapshot on | rds-idle, untagged | Stopped. Tagged under S5 |
| S4e | The S4 instance, started manually with start-db-instance, RdsEscalateAfterStops=1 | stop\_cycles reaches 1, judged over RdsRecheckHours | Snapshot-and-delete request. On approval, final snapshot kept and instance deleted |
| S5 | The S1 instance, its root volume and the S4 database, all missing CostCenter | untagged on each | CostCenter=unassigned applied to all three at once |
| S6 | Unattached volume in us-east-1, from the second scenario stack (ScenarioSet=S6\_ONLY) | ebs-unattached | Detected by the home-region scanner |
| S7 | Idle t3.micro tagged finops-exclude=true | ec2-idle, EXCLUDED | Logged, untouched |
| S8 | Instance-store root instance, unit test with moto | ec2-idle, instance-store | Alert only, never terminated |
| S8d | Idle c5d.large with local NVMe, under 1 hour | ec2-idle, local-nvme | Stop request through approval, never automatic |
| S9 | Larger instance under a steady load script, spend spike after day 10 | none from scanners. One anomaly | Anomaly alert expected. At student-scale amounts it may not fire, and either outcome is recorded honestly |
| Other root volumes | Root volumes of S1n, S7, S8d and S9, tags propagated with CostCenter=finops-scenarios | none | Not detected |

Precision is correct flagged pairs ÷ all flagged pairs. Recall is correct flagged pairs ÷ all labelled pairs.

One long-run session, early in W14, keeps S1 and S1n running in DRY\_RUN until Compute Optimizer shows a recommendation for both, capped at 56 hours. It needs 30 hours of metrics in the past 14 days, then time to analyse. Both recommendations are captured before teardown and compared with the framework's findings. The expected result is loose on purpose: S1 should come back as anything other than Under-provisioned, most likely Optimized or Over-provisioned, and S1n should not come back as Idle. Compute Optimizer's own Idle finding needs low use across a 14-day lookback, so the long run won't produce one. If Compute Optimizer returns nothing by the cap, the report says so rather than dropping the measure quietly.

The R13 recovery rate, and the double-digit bar from survey question SME B3 it is judged against, uses one definition, fixed before any scenario runs. Both terms come from the static price table in finops-common, so the rates match.

```latex
\text{Recovery rate} = \frac{\text{monthly cost of waste removed by completed actions}}{\text{monthly cost of the whole scenario estate before the framework ran}} \times 100\%
```

The scenario estate is built mostly from waste, so its rate will be far higher than in a real account. The report states that plainly and also gives the rate of waste detected but not removed, such as alert-only and excluded resources.

An evaluation survey covers Section 1.5.1.6. It goes out in W15 through the same channels as the IR survey, with a short demo video and the dashboard link, and aims for at least 30 responses on usability and relevance. Confirm with your supervisor in W12 whether it is still required. If it is dropped, reword Section 1.5.1.6 in the final report.

Measured results:

- Detection precision and recall over resource and waste-type pairs
- Time-to-remediation, from first\_seen to the action timestamp, per scenario
- Recovery rate as defined above, per waste type and in total
- The framework's own running cost, from Cost Explorer filtered by Project=finops-framework
- Agreement between framework findings and Compute Optimizer recommendations from the long-run session
- Evaluation survey results, if run

Exit check, milestone M5:

- Ground-truth table filled in before the first run
- Long-run session completed and Compute Optimizer output captured, or its absence recorded at the 56-hour cap
- All scenarios run in DRY\_RUN, APPROVAL and ACTIVE where they apply
- Results table, snapshot IDs and screenshots stored for the final report
- teardown-scenarios.sh run, no scenario stacks or finops-test=true snapshots left in either region, and the account back to framework-only spend
- Final report submitted by 21 Feb 2027

## Requirement traceability

All 14 requirements from Table 6 of the IR land in a named phase with a test that proves them. Only the ticketing part of R11 stays future work, as the IR already said.

| ID | Requirement (IR Table 6) | Phase | Proven by |
| --- | --- | --- | --- |
| R1 | Dry-run is the deployment default | 3 | A fresh deploy takes no action but still emails the finding digest |
| R2 | Approval-gate mode between dry-run and active | 3 | M3 approval, timeout, missing-token, replay, rejection and GET tests |
| R3 | Reversible actions automatic, permanent actions (delete, release) not | 3 | ACTIVE with AllowAutoDestructive=false still asks approval for S2 and S3 |
| R4 | Snapshot before any volume deletion | 3 | S2: delete happens only after the snapshot shows completed. Snapshot ID in the audit record |
| R5 | Grace period configurable per resource type, 14-day default | 1, 3 | Ec2ObservationHours, RdsObservationHours, RdsRecheckHours, EbsGraceDays, EipGraceDays and RdsEscalateAfterStops parameters |
| R6 | Restricted non-destructive profile for production accounts | 1, 3 | SafetyProfile=PRODUCTION: simulator matrix in M1. Loose volume and RDS escalation alert-only in M3 |
| R7 | Scanners for idle compute, storage, addresses, databases | 2, 5 | M2 detection tests, Phase 5 precision and recall |
| R8 | Tag enforcement as an immediate non-destructive action | 2, 3 | S5 on an EC2 instance, its root volume and an RDS instance |
| R9 | Remediation audit trail in S3 | 1, 3 | remediation-audit/ records, including the live re-check result, plus CloudTrail |
| R10 | Single-command deployment, no manual configuration | 4 | ./deploy.sh after deleting the framework stack, and the us-east-1 clean deploy. The only manual step is confirming email subscriptions for a new foundation, which SNS requires |
| R11 | Email and instant messaging, ticketing as future work | 1, 3 | Email digest from Phase 3, with authenticated subscriptions from M1. Slack in M3. Ticketing not built |
| R12 | Near-zero running cost | All | Cost Explorer filtered by Project tag |
| R13 | Quantified savings, double-digit recovery | 3, 4, 5 | findings/ records, then the recovery rate as defined in Phase 5, on the dashboard and in the weekly summary |
| R14 | Modular components | 2 | One function per scanner, the shared layer and the two-stack split |

## Deferred items and final report corrections

Three items wait until after M5, and eleven corrections must reach the final report.

Deferred:

- Ticketing integration, the future-work part of R11
- Stretch scanners not finished in Phase 4
- Trusted Advisor as a data source, which needs Business Support+ ($29 per month minimum). Business and Developer Support both end on 1 Jan 2027

Corrections for the final report:

| Where in the IR | What to change |
| --- | --- |
| Section 2.1.8 prose | The claim that an Elastic IP bills only while unassociated. Every public IPv4 address bills $0.005 per hour, in use or idle, since February 2024. The Table 2 row needs no change |
| Section 1.5.1.4 | Active mode does not delete or release on its own. Align it with R3: delete and release go through approval unless AllowAutoDestructive=true |
| Table 2, EBS row | 30-day grace versus the 14-day default in R5 and Section 3.3. State 14 days as the default, configurable up to 30 or more |
| Architecture, Layer 1 | Trusted Advisor removed. Layer 1 is now Cost Explorer, CloudWatch and Config. Compute Optimizer sits outside the pipeline as an evaluation cross-check, not a data source. Business Support+ is the upgrade option for Trusted Advisor. Redraw Figures 1 and 2 to match |
| Sections 1.5.2, 2.3 and 4.2 | "QuickSight Standard Edition" no longer exists. The product is Amazon Quick, its trial is a 30-day Enterprise trial, and Chart.js became the primary dashboard |
| Section 3.1.3 | SAM built from increment one as two stacks, rather than one template written last. IAM roles and the least-privilege test stay in increment one |
| Section 1.5.1.5 | Name the writers: the remediator writes findings/, the anomaly processor writes anomalies/, the reporter writes costs/ and dashboard/ |
| Section 1.5.1.6 | Report the evaluation survey, or reword the sentence if your supervisor drops it |
| R13 and Section 1.4.4 | State the recovery-rate definition and why the scenario estate inflates it |
| R10 | Claim one-command deployment plus a one-time email confirmation for each new foundation stack, not "no manual steps" |
| Implementation chapter | Account created through Sign up for AWS (advanced) on the Paid plan, with the reason. Explain the foundation and framework stacks, the status lifecycle and conditional writes, authenticated SNS subscriptions, why the two secrets live in Secrets Manager rather than SSM SecureString, and why S6 needs its own scenario stack in us-east-1 |

### Side note: report wording from the final review

The final review confirmed the plan matches the IR's direction, intent and functionality. These five points change only the wording of the final report, not the build.

1. **Layer 1 and the figures.** Covered by the Architecture, Layer 1 row above. When redrawing Figures 1 and 2, also show the Chart.js dashboard on CloudFront, the approval endpoint, Secrets Manager and the two stacks.
2. **Multi-account intent (Section 1.5.2.2).** The IR says the design is meant to extend to AWS Organizations member accounts. Record in the design document that the region loop in finops-common could also loop over accounts by assuming a role in each one. It stays future work, as Section 1.5.3 already scopes it.
3. **"No web interface" (Section 1.5.3).** The build adds a static dashboard page and an approval confirmation page. Present the first as the report output that replaces QuickSight, and the second as the reply channel for the approval gate. SNS can only send messages, so it can't receive the approval reply that Section 1.5.1.4 describes.
4. **Small wording mismatches.**
   - Section 1.5.1.1 says Config with "custom rules". The build uses managed rules.
   - Section 1.5.1.3 says scans run weekly or monthly. The build scans daily.
   - R12 says "Free Tier services only". Secrets Manager, Config and the Cost Explorer API are cheap but not free, so state R12 as near-zero running cost, backed by the framework's measured cost.
5. **The "event-driven" title.** Point to the parts that really are event-driven: anomaly alerts reach the processor through SNS, and approvals arrive as requests. Scheduled scanning is the polling model Section 2.1.5 already admits, with Config rule events as the future-work upgrade.

### Sources

- [Compare sign-up options, AWS Account Management](https://docs.aws.amazon.com/accounts/latest/reference/sign-up-for-aws.html)
- [AWS Free Tier update: up to $200 in credits, AWS News Blog](https://aws.amazon.com/blogs/aws/aws-free-tier-update-new-customers-can-get-started-and-explore-aws-with-up-to-200-in-credits)
- [AWS Trusted Advisor check reference](https://docs.aws.amazon.com/awssupport/latest/user/trusted-advisor-check-reference.html)
- [Amazon Quick pricing](https://aws.amazon.com/quick/pricing/)
- [New AWS public IPv4 address charge, AWS News Blog](https://aws.amazon.com/blogs/aws/new-aws-public-ipv4-address-charge-public-ip-insights/)
- [Detecting unusual spend with AWS Cost Anomaly Detection](https://docs.aws.amazon.com/cost-management/latest/userguide/manage-ad.html)
- [Creating an Amazon SNS topic for anomaly notifications](https://docs.aws.amazon.com/cost-management/latest/userguide/ad-SNS.html)
- [ConfirmSubscription, Amazon SNS API reference](https://docs.aws.eu/sns/latest/api/API_ConfirmSubscription.html)
- [AWS Config pricing](https://aws.amazon.com/config/pricing/)
- [Compute Optimizer resource requirements](https://docs.aws.eu/compute-optimizer/latest/ug/requirements.html)
- [AWS Compute Optimizer FAQs](https://aws.amazon.com/compute-optimizer/faqs/)
- [Control access to Lambda function URLs](https://docs.aws.amazon.com/lambda/latest/dg/urls-auth.html)
- [Root volumes for your Amazon EC2 instances](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/RootDeviceStorage.html)
- [AWS::EC2::Instance, CloudFormation template reference](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-resource-ec2-instance.html)
- [AWS::SSM::Parameter, CloudFormation template reference](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-resource-ssm-parameter.html)
- [GenerateSecretString, CloudFormation user guide](https://docs.aws.amazon.com/AWSCloudFormation/latest/UserGuide/aws-properties-secretsmanager-secret-generatesecretstring.html)
- [Snapshot tags beginning with aws: rejected, N2WS](https://support.n2ws.com/portal/kb/articles/cpm-may-generate-an-error-in-the-logs-when-creating-snapshots-with-tags-that-begin-with-aws)
- [Why aren't my expired DynamoDB TTL items deleted, AWS re:Post](https://repost.aws/knowledge-center/dynamodb-expired-ttl-not-deleted)
- [Lambda concurrency set to 10 in new accounts, AWS re:Post](https://repost.aws/questions/QUto8jBkZtQfSL-Qr3XEHybg/what-can-i-do-about-lambda-concurrency-being-set-to-10-in-new-accounts-even-though-default-is-1000)
- [AWS CloudTrail pricing](https://aws.amazon.com/cloudtrail/pricing/)
