# FinOps Framework: Design Document

Project: Event-driven serverless FinOps framework on AWS (FYP, TP071180 Chai Ming Xuan)
Build specification: FYP Development Plan 6.0_Final. Intent: Investigation Report (IR).
Status: Phase 1 (M1 design), updated in Phases 2, 3, 4 and 5. First written 2026-11-22. Account 048792022733, home region ap-southeast-1.

This document holds every number and rule the code is built against, so they can be checked here instead of being read out of the source. Section 3.1.3 of the IR asks for exactly that: thresholds written down with their observation windows where a supervisor can see them. When a later phase changes a value, the change goes here first.

---

## 1. Toolchain and versions

| Tool | Version | Used for |
| --- | --- | --- |
| AWS SAM CLI | 1.171.0 | Build and deploy of both stacks |
| AWS CLI | 2.39.5 | Verification commands, SSO login |
| Python | 3.12.10 (venv) | Lambda runtime match (python3.12, arm64), scripts, tests |
| boto3 | 1.43.126 | Scripts and, from Phase 2, function code |
| pytest | 9.2.0 | Unit tests |
| moto | 5.2.5 | AWS mocking in unit tests (no live calls from tests/) |
| Git | 2.50.1.windows.1 | Repository |
| Git Bash | GNU bash 5.2.37 | Runs deploy.sh |

---

## 2. Stacks, parameters and conventions

Two stacks, split by lifetime. finops-foundation holds data and account-wide resources and is never deleted. finops-framework holds everything that runs and can be deleted and redeployed (M4) without losing history, because nothing it owns is a record of anything.

| Stack | Holds | Deletion |
| --- | --- | --- |
| finops-foundation | Audit and reports buckets, CloudFront, SNS topics and subscriptions, state table, secrets, CloudTrail, Config, anomaly subscription, budget | Never. Data resources carry DeletionPolicy Retain |
| finops-framework | IAM roles, layer, Lambdas, schedules, approvals table, function URL, alarms | Safe. Reads foundation outputs through Fn::ImportValue (see Deviation D4) |

### 2.1 Framework parameters

| Parameter | Values | Default | Effect |
| --- | --- | --- | --- |
| Mode | DRY_RUN, APPROVAL, ACTIVE | DRY_RUN (R1) | What the remediator does with a due finding. Every mode sends finding alerts |
| AllowAutoDestructive | true, false | false | Only true lets ACTIVE delete EBS volumes and release EIPs without approval. RDS deletion always needs approval |
| SafetyProfile | LAB, PRODUCTION, FULL | LAB | LAB: delete and release only on finops-test=true. PRODUCTION (R6): no delete or release permission in the remediator role at all. FULL: any resource not excluded |
| Profile | STANDARD, TEST | STANDARD | TEST uses hour-scale windows so a test finishes in one session |
| EnableSlack | true, false | false | Creates the Slack notifier role and Lambda (W11) |
| ScanRegions | region list | all enabled regions | Regions the scanners loop over |
| FoundationStackName | stack name | finops-foundation | Prefix of the imported exports |
| Thresholds | see Section 3 | STANDARD values | Per-type windows and grace periods (R5) |

Deployed in Phase 1: FoundationStackName, SafetyProfile and EnableSlack only. The rest arrive with the functions that read them.

### 2.2 Tags and naming

| Tag or rule | Meaning |
| --- | --- |
| Project=finops-framework, finops-managed=true, CostCenter=finops-framework | Stack tags on both stacks, propagated to every taggable resource. Project and CostCenter are active cost allocation tags (backfilled from 2026-11-01) |
| finops-exclude=true | Exempts a resource. Scanners record it as EXCLUDED. The remediator role has an explicit deny on every write action against it |
| finops-test=true | Marks scenario resources and every snapshot the remediator makes from them. Under LAB, the only resources delete and release can touch |
| CostCenter | Required cost tag and the tag-enforcement target (R8). Default value applied by the remediator: unassigned. Scenario resources carry CostCenter=finops-scenarios unless they are S5 targets |
| Names | finops-component, with account and region in anything region-scoped (finops-audit-048792022733-ap-southeast-1). IAM role names left to CloudFormation, since IAM is global |

The AWS Config rule required-tags checks CostCenter on EC2 instances, EBS volumes and RDS instances only. REQUIRED_TAGS has no support for AWS::EC2::EIP, so Elastic IPs are covered by finops-scanner-tags alone.

---

## 3. Thresholds, observation windows and grace periods (R5)

| Parameter | STANDARD | TEST | Applies to | Why this value |
| --- | --- | --- | --- | --- |
| CpuThreshold | 5% | 5% | EC2 and RDS idle | An instance averaging under 5% CPU across a full week is doing close to nothing in a development account. The IR notes that the same figure can be legitimate in production (a quiet scheduler), which is why the threshold is a parameter and not a constant |
| Ec2ObservationHours | 168 | 1 | EC2 idle | One full week, so a weekly batch job is seen at least once before an instance is called idle |
| RdsObservationHours | 168 | 1 | RDS idle | Same reasoning as EC2. Idle also needs maximum DatabaseConnections of 0 over the window |
| RdsRecheckHours | 24 | 1 | RDS after a restart | AWS restarts a stopped RDS instance after 7 days. A full 168-hour window after every restart would leave it running and billing for another week, so a restarted instance the framework stopped is judged over 24 hours only |
| EbsGraceDays | 14 days | 1 hour | Unattached EBS volume | Survey question B1.2 split with no majority (three for 14 days, three for 7, two for 30+). 14 days is the longest value with more than one vote and sits inside the 30-day figure in IR Table 2 |
| EipGraceDays | 7 days | 1 hour | Unassociated Elastic IP | Releasing loses no data and a new address costs nothing to get, and 7 of 10 engineers in B1.1 would allow release without approval. A shorter grace than EBS matches that |
| RdsEscalateAfterStops | 3 | 3 (S4e runs with 1) | RDS idle across restarts | Three stop cycles is about three weeks of an instance coming back idle. After that, snapshot-and-delete is offered through approval instead of another stop |

TEST sets every hour value to 1 (plan, global conventions). Decided 2026-11-25 (Step 3.1): under TEST, EbsGraceDays and EipGraceDays each count as 1 hour, following the same rule, and rejected_until uses the same value. A volume detected at 10:00 is then alerted at 10:15 and its approval request sent at 11:15, inside one session. This fills a gap the plan left open and is not a deviation.

Approval links expire 72 hours after they are sent (STANDARD). Under TEST they expire after 1 hour (Deviation D8), so the M3 timeout check finishes in one session. A claim (IN_PROGRESS) older than 15 minutes is treated as a lost lease and returned to DETECTED by the sweep, under both profiles.

---

## 4. Detection rules and scanner results

### 4.1 Scanner results

For each resource it checks, a scanner returns one of three results. Only a clean result can clear a finding, so a failed API call never resolves anything.

| Result | When | Effect on a DETECTED record |
| --- | --- | --- |
| MATCH | The waste condition holds | last_seen and consecutive_hits updated |
| CLEAR | The condition is gone, in a region whose scan finished without error. Includes an instance that is stopped or terminated, or a resource that no longer exists | Becomes RESOLVED, consecutive_hits reset to 0 |
| UNKNOWN | The region's API call failed or timed out, or a running instance has missing metric data | No change. Logged as a scan warning |

Clear-down only ever touches DETECTED records. Once the framework stops an instance the record is REMEDIATED, so the stopped state can't resolve it. An instance someone else stopped does resolve, because its compute charge has really ended.

### 4.2 Per-scanner rules

All five scanners loop over every enabled region (or ScanRegions), use 256 MB memory and a 120-second timeout, and never act on what they find.

| Function | Waste type | MATCH | CLEAR | Extra recorded |
| --- | --- | --- | --- | --- |
| finops-scanner-ec2 | ec2-idle | Running, average CPUUtilization under CpuThreshold over Ec2ObservationHours | Stopped, terminated or missing | storage_class from RootDeviceType and DescribeInstanceTypes (ebs, local-nvme, instance-store). Missing metrics on a running instance gives UNKNOWN |
| finops-scanner-ebs | ebs-unattached | Status available, every region | Attached or deleted | In the home region, the ec2-volume-inuse-check Config result is stored as evidence |
| finops-scanner-eip | eip-unassociated | No AssociationId, every region | Associated or released | dns_referenced=true when any Route 53 A record in the account points at the address |
| finops-scanner-rds | rds-idle | Available, maximum DatabaseConnections 0 and CPU under CpuThreshold over RdsObservationHours | Stopped or deleted (DETECTED records only) | restarted_at when an instance the framework stopped is available again, then judged over RdsRecheckHours. Still idle moves REMEDIATED back to DETECTED with stop_cycles + 1 |
| finops-scanner-tags | untagged | EC2 instance, EBS volume, Elastic IP or RDS instance with no CostCenter tag (R8) | Tag present | Uses each service's own Describe call, so resources that never had a tag are found too |

---

## 5. DynamoDB key schema

### 5.1 finops-resource-state (foundation, Retain, Phase 2)

On-demand capacity. Kept in the foundation so M4's framework redeploy keeps the history.

| Element | Name | Type | Notes |
| --- | --- | --- | --- |
| Partition key | resource_arn | S | As the plan specifies |
| Sort key | waste_type | S | Added by Deviation D7 (2026-11-23). One item per resource and waste type |
| GSI status-index | partition key status, sort key last_seen | S, S | Used by the remediator sweep and claim steps, and by the reporter |

| Attribute | Type | Set by | Meaning |
| --- | --- | --- | --- |
| resource_type | S | Scanner | ec2-instance, ebs-volume, eip, rds-instance |
| region | S | Scanner | Region the resource lives in |
| waste_type | S | Scanner | ec2-idle, ebs-unattached, eip-unassociated, rds-idle, untagged |
| first_seen, last_seen | S (ISO 8601 UTC) | Scanner | first_seen restarts when RESOLVED returns to DETECTED |
| consecutive_hits | N | Scanner | Reset to 0 on CLEAR |
| status | S | Scanner, remediator | Section 7 |
| est_daily_cost_usd | N | Scanner | From the static price table (Section 10) |
| alerted_at | S | Remediator | Set once per appearance, conditional on being empty |
| claimed_at | S | Remediator | Lease start for IN_PROGRESS and SNAPSHOT_PENDING |
| approval_token, approval_expires_at | S, S | Remediator | Set in the same write that moves the record to PENDING_APPROVAL |
| rejected_until | S | Remediator | now + the type's grace period after a Reject |
| failure_count | N | Remediator | Two failures hold the record in FAILED |
| action_taken | S | Remediator | stop, tag, snapshot, delete, release, snapshot-and-delete, alert-only |
| snapshot_id | S | Remediator | EBS or RDS snapshot created before a delete |
| stop_cycles, restarted_at | N, S | Scanner | RDS restart tracking |
| storage_class | S | Scanner | ebs, local-nvme or instance-store |
| dns_referenced | BOOL | Scanner | EIP has a matching Route 53 A record |

> Key decision (Deviation D7, 2026-11-23). With resource_arn as the only key, one resource could hold one record and one waste_type. S1 and S4 each carry two findings (idle and untagged), and Phase 5 scores resource and waste-type pairs separately, so under the conditional-write rule the second scanner's PutItem would fail attribute_not_exists and its finding would be lost. The table therefore adds sort key waste_type. Each pair is its own item with its own status, so an untagged finding can be tagged at once while the idle finding on the same resource waits for approval. The partition key, the attributes, status-index and the IAM permissions are unchanged. Two alternatives were rejected: a single concatenated key (resource_arn#waste_type) loses the Query for all findings on one resource, and a map of findings inside one item can't be indexed by status-index. Deployed in finops-foundation on 2026-11-23 and exported as finops-foundation-StateTableName and finops-foundation-StateTableArn.

### 5.2 finops-approvals (framework, Phase 3)

| Element | Name | Type | Notes |
| --- | --- | --- | --- |
| Partition key | token | S | HMAC-signed with finops/approval-signing-key |
| Attributes | resource_arn, waste_type, action, expires_at, used | S, S, S, N or S, BOOL | expires_at is 72 hours ahead. The handler compares it with the current time itself. waste_type (D7) lets the remediator rebuild the state-table key |
| TTL | expires_at | | Housekeeping only. Expired items can linger for days before DynamoDB removes them, so validity never depends on TTL |

Losing this table in an M4 redeploy is safe. The sweep resets any PENDING_APPROVAL record whose approval_token no longer exists.

---

## 6. Conditional-write rule

Every write to finops-resource-state is conditional, from scanners and remediator alike.

| Write | Call | Condition |
| --- | --- | --- |
| New record | PutItem | attribute_not_exists(resource_arn). With the D7 composite key, this checks whether an item exists for that exact resource_arn and waste_type pair |
| Any other change | UpdateItem | status = the status the writer just read (plus any extra guard the transition needs, such as attribute_not_exists(alerted_at) for the alert step) |

A failed condition means another function moved the record first. It is logged as skipped and is not an error, so it never trips the CloudWatch error alarms. The remediator holds no PutItem on the state table at all (checked in the IAM matrix), so it can only move records that a scanner created.

---

## 7. Finding status lifecycle

Every record moves only along these transitions. The sweep runs as the first step of every scheduled remediator run. Three transitions also clear alerted_at, so a finding that comes back is alerted again.

| From | To | Set by | Condition |
| --- | --- | --- | --- |
| (none) | DETECTED | Scanner | First MATCH |
| (none) or DETECTED | EXCLUDED | Scanner | Resource tagged finops-exclude=true |
| EXCLUDED | DETECTED | Scanner | Tag removed and still MATCH. Clears alerted_at |
| DETECTED | RESOLVED | Scanner | CLEAR |
| RESOLVED | DETECTED | Scanner | MATCH again. first_seen restarts. Clears alerted_at |
| DETECTED | IN_PROGRESS | Remediator | Threshold or grace passed, rejected_until absent or past. Sets claimed_at |
| IN_PROGRESS | RESOLVED | Remediator | Live re-check gives CLEAR |
| IN_PROGRESS | DETECTED | Remediator | Live re-check gives UNKNOWN. No action taken, logged |
| IN_PROGRESS | PENDING_APPROVAL | Remediator | Action needs approval. Token sent. The same write sets approval_token and approval_expires_at = now + 72 hours |
| IN_PROGRESS | SNAPSHOT_PENDING | Remediator | EBS snapshot started, snapshot_id stored |
| IN_PROGRESS | REMEDIATED | Remediator | Stop, tag, release or RDS delete completed |
| IN_PROGRESS | FAILED | Remediator | Action errored. failure_count + 1, alert sent |
| IN_PROGRESS | DETECTED | Sweep | claimed_at older than 15 minutes (lease expired, for example after a timeout) |
| PENDING_APPROVAL | IN_PROGRESS | Remediator, from the handler | Valid Approve POST before approval_expires_at |
| PENDING_APPROVAL | REJECTED | Remediator, from the handler | Valid Reject POST. rejected_until = now + that type's grace period |
| PENDING_APPROVAL | DETECTED | Sweep | approval_expires_at passed, or GetItem on approval_token finds nothing in finops-approvals. Clears approval_token |
| REJECTED | DETECTED | Sweep | rejected_until passed |
| SNAPSHOT_PENDING | REMEDIATED | Remediator | Claimed by refreshing claimed_at. Snapshot completed, volume still unattached, volume deleted |
| SNAPSHOT_PENDING | RESOLVED | Remediator | Snapshot completed but the volume was reattached. Snapshot kept |
| SNAPSHOT_PENDING | FAILED | Remediator | Snapshot ended in error |
| REMEDIATED | DETECTED | Scanner | An instance the framework stopped is running or available again and still idle over RdsRecheckHours (RDS) or Ec2ObservationHours (EC2). For RDS, stop_cycles + 1. Clears alerted_at |
| REMEDIATED | RESOLVED | Scanner | An instance the framework stopped is running again and busy |
| FAILED | DETECTED | Scanner | MATCH again and failure_count is 1. One retry only |
| FAILED | (held) | n/a | failure_count reaches 2. Stays FAILED until reset by hand, with an alert |

When an RDS record re-enters DETECTED with stop_cycles at or above RdsEscalateAfterStops, the remediator plans snapshot-and-delete through approval instead of another stop.

---

## 8. Remediation by mode

| Waste condition | DRY_RUN | APPROVAL | ACTIVE (AllowAutoDestructive=false) |
| --- | --- | --- | --- |
| Idle EC2, EBS-backed | Alert | Alert, then stop after approval | Alert, then stop after the observation window |
| Idle EC2, EBS-backed with local NVMe (d types) | Alert | Alert, then stop after approval. The request warns that local data is lost | Same as APPROVAL, never automatic |
| Idle EC2, instance-store root | Alert | Alert | Alert only, never terminated. Hard-coded |
| Unattached EBS volume | Alert | Alert, then snapshot after approval once EbsGraceDays has passed. Delete on a later run once the snapshot completes | Same as APPROVAL. Automatic only if AllowAutoDestructive=true |
| Unassociated Elastic IP | Alert | Alert, then release after approval once EipGraceDays has passed. Alert only if dns_referenced=true | Same as APPROVAL. Automatic only if AllowAutoDestructive=true and no DNS match |
| Idle RDS instance | Alert | Alert, then stop after approval. Re-stop after a restart | Alert, then stop, and stop again after each restart |
| RDS idle for RdsEscalateAfterStops cycles | Alert | Snapshot-and-delete request through approval. Alert only under PRODUCTION | Same as APPROVAL. Deletion keeps a final snapshot |
| Missing CostCenter tag | Alert | Alert, then tag immediately | Alert, then tag immediately |

Under SafetyProfile=PRODUCTION every delete and release row becomes alert only, whatever the mode, because the role can't perform them. An external DNS provider outside the account can't be checked from Route 53, and that gap is why EIP release stays behind approval by default.

Snapshots made by the remediator copy the source's tags except any key starting with aws:. CloudFormation adds aws:cloudformation:* tags to stack resources and EC2 rejects that prefix, which would fail the whole CreateSnapshot call.

---

## 9. IAM matrix

One role per function, each trusting lambda.amazonaws.com only, names generated by CloudFormation and published as finops-framework outputs. Deployed 2026-11-22 (Step 1.14).

### 9.1 Permissions per role, as deployed

| Role | Allowed | Resource scope |
| --- | --- | --- |
| ScannerEc2 | ec2:DescribeRegions, DescribeInstances, DescribeInstanceTypes; cloudwatch:GetMetricData | * (Describe and GetMetricData take no resource ARN) |
| ScannerEbs | ec2:DescribeRegions, DescribeVolumes; config:GetComplianceDetailsByConfigRule | *; config-rule/* in this account and region |
| ScannerEip | ec2:DescribeRegions, DescribeAddresses; route53:ListHostedZones, ListResourceRecordSets | *; hostedzone/* |
| ScannerRds | ec2:DescribeRegions; rds:DescribeDBInstances; cloudwatch:GetMetricData | * |
| ScannerTags | ec2:DescribeRegions, DescribeInstances, DescribeVolumes, DescribeAddresses; rds:DescribeDBInstances | * |
| Every scanner | dynamodb:GetItem, PutItem, UpdateItem, Query | finops-resource-state and status-index |
| Remediator: write | ec2:StopInstances, CreateSnapshot, CreateTags; rds:StopDBInstance, CreateDBSnapshot, AddTagsToResource | Instances, volumes, elastic IPs, snapshots and DB instances/snapshots in this account, any region |
| Remediator: destructive | ec2:DeleteVolume, ReleaseAddress; rds:DeleteDBInstance | LAB: only with aws:ResourceTag/finops-test=true. PRODUCTION: statement absent. FULL: no tag condition |
| Remediator: guard | Explicit Deny on all nine write actions above | Any resource with aws:ResourceTag/finops-exclude=true |
| Remediator: re-check | ec2:DescribeInstances, DescribeInstanceTypes, DescribeVolumes, DescribeSnapshots, DescribeAddresses; rds:DescribeDBInstances, DescribeDBSnapshots; cloudwatch:GetMetricData; route53:ListHostedZones, ListResourceRecordSets | * ; hostedzone/* |
| Remediator: data | dynamodb:GetItem, UpdateItem, Query (state table and index); GetItem, PutItem (finops-approvals); s3:PutObject remediation-audit/* (audit bucket) and findings/* (reports bucket); sns:Publish finops-alerts and finops-approvals; secretsmanager:GetSecretValue signing key | Named resources only |
| ApprovalHandler | dynamodb:GetItem, UpdateItem on finops-approvals; secretsmanager:GetSecretValue signing key; lambda:InvokeFunction finops-remediator | Named resources only |
| AnomalyProcessor | s3:PutObject anomalies/* (reports bucket); sns:Publish finops-alerts | Named resources only |
| Reporter | ce:GetCostAndUsage; dynamodb:Query (state table and index); s3:PutObject costs/* and dashboard/*; sns:Publish finops-alerts | * for Cost Explorer, named resources otherwise |
| SlackNotifier (EnableSlack) | secretsmanager:GetSecretValue finops/slack-webhook-?????? | Named secret only |
| Scheduler (Step 3.4, not a function role) | lambda:InvokeFunction on the five scanners and finops-remediator. Trusts scheduler.amazonaws.com only, with aws:SourceAccount = this account | The six function ARNs only |
| Every role | logs:CreateLogStream, PutLogEvents | Its own /aws/lambda/finops-* log group only |

Choices inside the plan's wording, made in Step 1.14:

- Every scanner holds ec2:DescribeRegions, because the region iterator has to list enabled regions before it can loop over them.
- cloudwatch:GetMetricData sits on the EC2 and RDS scanners only. The EBS, EIP and tag scanners never read a metric, so the plan's broader wording was narrowed.
- No role holds logs:CreateLogGroup. The framework stack creates each log group with 30-day retention, which keeps the retention setting in the template.
- dynamodb:PutItem cannot be limited to new records through IAM, since there is no condition key for it. The conditional-write rule (Section 6) enforces that in code.

### 9.2 Least-privilege test result (M1)

The policy simulator (SimulatePrincipalPolicy) was run on all ten roles with 280 cases: every deny the plan lists, plus an allow case for each permission a role needs, so a role that denied everything would fail. Tag cases were passed as context entries, since the simulator doesn't read real tags. Script: scripts/iam_matrix.py.

| Run | Date (MYT) | Result | Evidence |
| --- | --- | --- | --- |
| SafetyProfile=LAB | 2026-11-22 16:48 | 280 passed, 0 failed, 0 skipped (105 allowed, 167 implicitDeny, 8 explicitDeny) | docs/evidence/iam-matrix-LAB-20261122-1648.md and .csv |
| SafetyProfile=PRODUCTION | 2026-11-22 16:58 | 280 passed, 0 failed, 0 skipped | docs/evidence/iam-matrix-PRODUCTION-20261122-1658.md and .csv |

Only rows 164 to 167 differ between the runs: remediator DeleteVolume (ap-southeast-1 and us-east-1), ReleaseAddress and DeleteDBInstance on finops-test=true resources are allowed under LAB and implicitDeny under PRODUCTION. Writes on finops-exclude=true resources return explicitDeny under both. "Missing context" on a deny row means the tag was not supplied, which is the untagged case being tested.

---

## 10. Static price table

Price date: **2026-11-22**. Source: AWS Price List API GetProducts (us-east-1 endpoint), public on-demand terms, retrieved by scripts/price_snapshot.py. Raw rows with usage types and effective dates: docs/evidence/price-snapshot-20261122.json. Effective dates are 2026-11-01 for every row except public IPv4 (2026-11-17). Linux, shared tenancy, RDS Single-AZ. USD.

The framework never calls the Pricing API at run time. This same table is copied into finops-common in Phase 2 and feeds the scanners (est_daily_cost_usd), the reporter and the R13 recovery rate, so all three agree.

| Item | Unit | ap-southeast-1 | us-east-1 | Scenario use |
| --- | --- | --- | --- | --- |
| EC2 t3.micro | per hour | 0.0132 | 0.0104 | S1, S1n, S7 |
| EC2 t3.small | per hour | 0.0264 | 0.0208 | |
| EC2 t3.medium | per hour | 0.0528 | 0.0416 | |
| EC2 t3.large | per hour | 0.1056 | 0.0832 | S9 candidate |
| EC2 m5.large | per hour | 0.1200 | 0.0960 | S9 candidate |
| EC2 c5d.large | per hour | 0.1120 | 0.0960 | S8d |
| EBS gp3 | per GB-month | 0.096 | 0.080 | S1r, S2, S2n, S6, root volumes |
| EBS gp2 | per GB-month | 0.120 | 0.100 | |
| EBS io1 | per GB-month (storage only, IOPS extra) | 0.138 | 0.125 | |
| EBS st1 | per GB-month | 0.054 | 0.045 | |
| EBS sc1 | per GB-month | 0.018 | 0.015 | |
| EBS standard (magnetic) | per GB-month | 0.080 | 0.050 | |
| EBS snapshot, standard tier | per GB-month | 0.050 | 0.050 | S2 snapshot |
| Public IPv4 address, idle | per hour | 0.005 | 0.005 | S3, S3n |
| Public IPv4 address, in use | per hour | 0.005 | 0.005 | |
| RDS db.t4g.micro PostgreSQL | per hour | 0.025 | 0.016 | S4 candidate |
| RDS db.t4g.micro MySQL | per hour | 0.025 | 0.016 | S4 candidate |
| RDS db.t3.micro PostgreSQL | per hour | 0.028 | 0.018 | |
| RDS db.t3.micro MySQL | per hour | 0.026 | 0.017 | |
| RDS gp2 storage | per GB-month | 0.138 | 0.115 | S4 (20 GB) |
| RDS gp3 storage | per GB-month | 0.138 | 0.115 | |
| RDS backup and snapshot storage beyond the free allocation | per GB-month | 0.095 (provisional) | 0.095 (provisional) | S4e final snapshot |

Notes on the snapshot:

- gp3 rows are baseline storage only (3,000 IOPS and 125 MB/s included). Extra provisioned IOPS or throughput is not in the table, so a gp3 volume above baseline is under-costed. Acceptable for the scenario estate, which stays at baseline.
- RDS backup storage is marked provisional. The rows kept were the Oracle (ap-southeast-1) and RDS Custom (us-east-1) entries, and the figure matches the standard RDS rate, but it is re-checked with an engine filter when finops-common's table is built in Phase 2.
- Instance types outside this table get an estimate of "unknown" rather than a guess. The scanners still record the finding, so detection never depends on the price table.

Worked figures for the R13 denominator, from the formulas below: a t3.micro in Singapore is 0.0132 × 730 = 9.64 USD per month, a 1 GiB gp3 volume is 0.096 USD per month, and an idle public IPv4 address is 0.005 × 730 = 3.65 USD per month.

Cost formulas, fixed now so every component computes the same way:

| Quantity | Formula |
| --- | --- |
| Monthly cost of an hourly resource (EC2, RDS instance, public IPv4) | hourly price × 730 |
| Monthly cost of storage (EBS, RDS storage, snapshots) | price per GB-month × size in GiB |
| est_daily_cost_usd | monthly cost × 12 ÷ 365 |
| Saving from stopping EC2 or RDS | instance hours only. The EBS root volume and RDS storage keep billing while stopped |
| Saving from deleting an EBS volume | volume storage, minus the snapshot kept (snapshot storage is charged only for the blocks used) |
| Saving from releasing an Elastic IP | the public IPv4 charge. Every public IPv4 address bills hourly whether in use or idle, since February 2024 |
| Saving from snapshot-and-delete of RDS | instance hours plus storage, minus the final snapshot |

### 10.1 Pricing Calculator check (M1)

The plan's cost table was checked in the public AWS Pricing Calculator on 2026-11-22, Region Asia Pacific (Singapore). Evidence: docs/evidence/pricing-calculator-20261122.pdf (holds the share link). Share link: https://calculator.aws/#/estimate?id=5a8eda171678586bf3961be04fecdbe1a2a54f17 (valid one year from creation, so the PDF is the lasting copy).

The calculator works in months, so framework services (A lines) are entered at a normal monthly rate and test resources (B lines) are entered as the whole project's usage in one month. Free-tier services (Lambda, DynamoDB, SNS, S3, EventBridge, one CloudTrail trail) are left out because the calculator doesn't apply the free tier. The build runs 16 weeks, about 3.68 months.

| # | Calculator line | Calculator monthly (USD) | Project total (USD) | Plan line (USD) | Check |
| --- | --- | --- | --- | --- | --- |
| A1 | Secrets Manager, 2 secrets, 1,000 API calls | 0.81 | 2.20 (5.5 secret-months: signing key about 4 months, Slack about 1.5) | 2.20 | Matches |
| A2 | AWS Config, 100 continuous CIs, 300 rule evaluations | 0.61 | 2.25 (× 3.68 months) | 1 to 2 | About 12% above the top of the plan's range. CI and evaluation counts are assumptions, checked against real Config spend in Cost Explorer once a full month exists |
| B1 | EC2 t3.micro × 2, 150 h each | 3.96 | 3.96 | 4 | Matches |
| B2 | EC2 t3.micro × 2, 56 h (Compute Optimizer long run) | 1.48 | 1.48 (root volumes counted in B5) | about 1.70 | Matches |
| B3 | EC2 c5d.large, 1 h (S8d) | 0.11 | 0.11 | under 0.50 | Matches |
| B4 | EC2 m5.large, 24 h (S9) | 2.88 | 2.88 | 3 | Matches |
| B5 | EBS gp3 20 GB-months (test volumes, roots, snapshots) | 1.92 | 1.92 | 2 | Matches |
| B6 | RDS PostgreSQL db.t4g.micro, 96 h, gp2 20 GB | 5.16 | 2.76 (instance 2.40 + storage 20 GB for 96 h, 0.36) | 4 | Under the plan. The calculator charges a full month of storage (2.76), which a 96-hour test never pays |
| | **Calculator total** | **16.93 per month** | | | |

Worked from the price table, not the calculator: public IPv4 for about 100 hours (0.50), about 50 Cost Explorer API calls at 0.01 each (0.50).

Each of these stays under the plan's ceiling, about 3.00 in all: CloudWatch metric reads, RDS final snapshots, the Route 53 test zone, the us-east-1 clean-deploy test and the free-tier framework services.

| Result | USD |
| --- | --- |
| Calculator-backed and price-table items | 18.56 |
| With every remaining item at its plan ceiling | 21.56 |
| Plan estimate | about 20 to 25 |
| Starting credit | 100 |

The estimate lands at or just under the bottom of the plan's range and about a fifth of the credit, as the plan expected. The one line above its plan figure is AWS Config, and the gap is small enough that the plan's guardrail (finops-dev-monthly at 10 USD a month) catches it long before it matters.

A first entry of B6 came out at 49.69 USD a month because the calculator added a charge the configuration summary didn't show. It was corrected to 5.16 before export.

---

## 11. Future work noted in the design

The region loop in finops-common could also loop over AWS Organizations member accounts by assuming a role in each one, as Section 1.5.2.2 of the IR intends. It stays future work, as Section 1.5.3 already scopes it. Ticketing (the rest of R11), the stretch scanners and Trusted Advisor (needs Business Support+) are also deferred.

Cost Anomaly Detection also publishes "Anomaly Detected" events to Amazon EventBridge (source aws.ce). The build takes anomalies through the SNS subscription the plan names (finops-anomaly-sub to finops-anomaly-raw, Section 13.11). An EventBridge rule on that source could feed the anomaly processor instead of, or beside, the SNS topic, without a topic policy for costalerts.amazonaws.com. It stays future work.

---

## 12. Deviations from Plan 6.0_Final

| ID | Deviation | Status |
| --- | --- | --- |
| D1 | AWS Organizations created (management account only), because IAM Identity Center permission sets need an organization instance | Accepted 2026-11-09 |
| D2 | Cost allocation tags activated after the first foundation deploy, because AWS lists a tag key only once it is on a resource. Backfilled from 2026-11-01 | Closed 2026-11-22 |
| D3 | AWSServiceRoleForConfig is not managed by finops-foundation. The recorder references it by ARN, after the first part 3 deploy deadlocked and the rollback kept the role | Accepted 2026-11-20 |
| D4 | Resources that later phases create are referenced by ARNs built from their fixed names, because their foundation exports don't exist yet. Each switches to Fn::ImportValue or !GetAtt in the phase that creates it | Temporary, open since 2026-11-22. State table and status-index switched to Fn::ImportValue 2026-11-23 (Step 2.1c). Reports bucket and finops-approvals topic switched 2026-11-25 (Step 3.2h). finops-remediator log group (Step 3.4), finops-approvals table (Step 3.5a) and finops-approval-handler log group (Step 3.5b) switched to !GetAtt 2026-11-25. The approval handler's InvokeRemediator resource stays the fixed function name for good, because !GetAtt would be circular (the remediator's APPROVAL_URL depends on the handler). finops-anomaly-processor log group switched to !GetAtt (Step 3.7). Left: finops/slack-webhook secret, Slack notifier and reporter log groups |
| D5 | Budget recipient verified once through the emailed console link. AWS Budgets has required this for recipients added from 2026-09-30, and an unverified recipient gets no alerts. It is not an SNS subscription, so the CLI-only rule for SNS doesn't apply | Accepted 2026-11-22 |
| D6 | M1's "anomaly monitor shows Active" is evidenced by a same-day LastEvaluatedDate and the monitor's month-to-date spend, because the console and API no longer expose a monitor status | Accepted 2026-11-22 |
| D7 | finops-resource-state adds sort key waste_type to the plan's partition key resource_arn. Without it, two waste types on one resource (S1, S4) collide under attribute_not_exists and the second finding is lost, though Phase 5 scores them separately. finops-approvals gains a waste_type attribute so the remediator can rebuild the key | Accepted 2026-11-23 |
| D8 | Under Profile=TEST, approval links expire after 1 hour instead of the plan's 72 hours. STANDARD keeps 72 hours. With 72 hours, the M3 check "an approval link that times out returns the record to DETECTED" could not finish in one session, and editing the expiry by hand would be weaker evidence. The value sits in settings.py beside the other TEST values; no template parameter is added | Accepted 2026-11-25 (TEST only) |
| D9 | The M3 check "an anomaly from the monitor reaches the alert email in normalised form and lands under anomalies/" is run with a sample message (scenarios/anomaly-sample.json, AWS's documented format) published to finops-anomaly-raw, not with an anomaly raised by the monitor. Spend in this account (about $0.04 a month) stays far below the subscription's $1 threshold, and AWS documents no way to make Cost Anomaly Detection send a test alert. The sample proves the path from the topic onward; the leg from the monitor to the topic rests on the M1 check (subscriber CONFIRMED). The sample is marked anomalyId finops-test-* and subscriptionName finops-m3-sample. A real anomaly is still tested in Phase 5 (S9), and any real anomaly before then also counts | Accepted 2026-11-28 |
| D10 | The plan's cost basis (decision 8: spend kept under the USD 100 sign-up credit) no longer holds. The Free Tier credit (ID 10070388781) expired on 2026-11-09 with USD 99.23 unused, because creating the AWS Organization for IAM Identity Center (D1) ends Free Tier credits at once, and the account can't earn more. AWS Support confirmed the cause and declined to reinstate it (case 179621297600323, 2026-12-03). The November 2026 bill was USD 0.00 (the credit covered USD 0.77 of use); every charge from December 2026 is billed. The build is unchanged: the budget has excluded credits since Phase 1, so its alerts already track real spend. Spend from 2026-12-01 to the 16 Dec submission (D11) is estimated at about USD 10 (Phase 5 scenario sessions about 8, framework running cost about 2), plus about USD 1.5 to 2 a month on STANDARD for as long as the framework is kept running after submission | Accepted 2026-12-03 |
| D11 | The final submission is 16 Dec 2026 (user, 2026-12-03), not 21 Feb 2027 as Plan 6.0_Final's schedule and M5 exit check say. Phase 5 is compressed into 3 to 14 Dec, with 15 Dec kept spare. Nothing in the build changes. What moves (Section 15): the final deployment (Profile STANDARD) follows Session 3 on 7 Dec instead of coming before January; the framework's running cost is measured on STANDARD over 8 to 12 Dec instead of January 2027 (Sections 15.6 and 15.10); the survey runs 7 to 8 Dec instead of W15; the Amazon Quick trial runs 8 to 12 Dec. Moved a day earlier on 2026-12-05, when Session 2 finished a day early: Session 3 and the final deployment 6 Dec, running cost on STANDARD over 7 to 12 Dec, survey 6 to 8 Dec, Amazon Quick 7 to 11 Dec (Section 15.1) | Accepted 2026-12-03 |
| D12 | Amazon Quick is not evaluated, and the Chart.js dashboard on CloudFront is the only dashboard. The Quick account was created on 2026-12-06 at 17:57:59 MYT, on the Enterprise plan with the signing-up user as Admin Pro (Enterprise). Its console (Manage subscriptions, Manage users) showed no trial or end date, so the account was taken to have no trial (a Paid plan account that is the management account of an Organization, D1). Without a trial it would cost USD 40 per user per month plus a USD 250 per month account fee, and the pricing pages don't say whether charges are prorated, so it was deleted unused before 18:24 MYT (no dataset, analysis or SPICE import). The sign-up confirmation email, read at 23:3x MYT, shows the account did have a 30-day free trial with subscription and infrastructure fees waived. Deleting the account forfeited the trial, and a second trial on re-subscribing is not confirmed, so Quick is not retried. The role aws-quicksight-service-role-v0 and its four customer-managed policies were deleted at 18:4x MYT. M4 bullet 8 (subscription confirmed cancelled) is met by the deletion. The IR already named a Chart.js page reading the same S3 data as the fallback if Quick could not be used (IR Section 2.3), and Plan 6.0_Final made Chart.js the primary dashboard. The manifest helper (scripts/quick_manifest.py, which lists only the non-empty findings/ and anomalies/ files) stays in the repository, unused. The December bill on 2026-12-07 had no Amazon Quick line, so the account left no charge | Accepted 2026-12-06 |

---

## 13. finops-common layer (Phase 2, Step 2.2)

Lambda Layer finops-common, version 1.0.0, declared in template.yaml as CommonLayer (python3.12, arm64). Prebuilt layout: the code sits in layers/common/python/finops_common/, the path Lambda puts on sys.path (/opt/python). The layer has no third-party dependencies (boto3 ships with the runtime), so `sam deploy` zips the folder as it is and deploy.sh needs no `sam build` step. Packaging is not specified by the plan, so this is a choice, not a deviation.

| Module | Holds |
| --- | --- |
| constants | Status names, scan results, waste types, resource types, storage classes, control tags |
| log | Structured logger: one JSON object per line (ts, level, component, event, fields) on stdout, for CloudWatch Logs Insights |
| settings | Parameters from environment variables with the Section 3 STANDARD defaults. Profile=TEST sets the three hour values to 1. Invalid values fail the invocation |
| regions | Region list (ScanRegions, or DescribeRegions with AllRegions=false), and for_each_region(), which runs a scan per region (6 threads, 5 s connect and 20 s read timeouts, 3 attempts) and reports clean and failed regions. Every client comes from one shared boto3 Session, created under a lock, so all clients share one parsed API model. A Session per region peaked at about 600 MB over 17 regions and was killed at 256 MB in the Step 2.3 smoke test. The shared Session peaks at about 100 MB |
| prices | The Section 10 table and formulas. Anything missing returns None |
| state | The Section 7 transition table, decide(), and StateStore with the Section 6 conditional writes |

How the state helpers apply the plan. Where the plan doesn't say, the choice is marked as such.

| Rule | Behaviour |
| --- | --- |
| Transition table | Each Section 7 row is a (from, to) pair with the actors allowed to make it: 23 pairs, because IN_PROGRESS to DETECTED is shared by the remediator and the sweep, and "held" is not a move. Any other move raises InvalidTransition, which is a programming error. A same-status write (refreshing last_seen or claimed_at) is allowed |
| Conditional writes | put_new: PutItem with attribute_not_exists(resource_arn). transition: UpdateItem conditioned on status = the status just read, plus an optional extra guard (for example attribute_not_exists(alerted_at)). A failed condition logs conditional_write_skipped at INFO and returns False. Any other DynamoDB error is raised |
| Reads | GetItem uses ConsistentRead, so the condition is built from the latest status. query_status reads status-index (projection ALL) and pages through every result |
| UNKNOWN | No write. Logged as scan_unknown at WARNING |
| Clear-down of unseen resources | reconcile_missing() resolves DETECTED records the scan didn't see, only in regions that scanned cleanly. Scanners pass every resource they evaluated, whatever the result, so an UNKNOWN resource is never cleared this way |
| Excluded resources (choice) | A record is created as EXCLUDED only when the resource also matches the waste condition. A busy excluded instance has no finding, so it gets no record |
| Remediator-owned statuses (choice) | Scanners never write IN_PROGRESS, PENDING_APPROVAL, REJECTED or SNAPSHOT_PENDING records. The remediator's live re-check and the sweep move them |
| REMEDIATED | Only ec2-idle and rds-idle can leave REMEDIATED through a scanner, and only when the resource is running or available again: idle goes to DETECTED (rds-idle stop_cycles + 1, clears alerted_at and restarted_at), busy goes to RESOLVED. A stopped or deleted resource leaves the record REMEDIATED. mark_restarted() sets restarted_at once |
| EXCLUDED to DETECTED (choice) | first_seen is kept and only alerted_at is cleared, as Section 7 says. Only RESOLVED to DETECTED restarts first_seen |
| FAILED | failure_count 1 and MATCH goes back to DETECTED once. At failure_count 2 the record is held |
| Counters | consecutive_hits is 1 on create and on re-entry to DETECTED, +1 on each further MATCH, and 0 on RESOLVED. failure_count starts at 0. stop_cycles starts at 0 for ec2-idle and rds-idle |
| Timestamps | ISO 8601 UTC with seconds and a Z suffix (2026-11-23T01:00:00Z), so last_seen sorts correctly as the status-index sort key |
| Numbers | Floats are stored as Decimal. est_daily_cost_usd is left out when the price table has no entry |

Unit tests for the layer: tests/test_common_*.py, 69 cases, pytest with moto. The test table is built from foundation.yaml's own ResourceStateTable definition, so the tests use the deployed key schema. They include the D7 case (two waste types on one resource), a lost conditional write, a create race, a failed region, the REMEDIATED cases, the FAILED retry limit, and every snapshot row against the price module.

### 13.1 finops-scanner-ec2 (Step 2.3)

Code in src/scanner_ec2/app.py. Settings: 256 MB, 120 s, python3.12 arm64, layer finops-common, role ScannerEc2Role, log group /aws/lambda/finops-scanner-ec2 (30 days, created by the stack and set through LoggingConfig). Environment: PROFILE, SCAN_REGIONS, STATE_TABLE_NAME (imported), CPU_THRESHOLD, EC2_OBSERVATION_HOURS, LOG_LEVEL.

| Rule | Behaviour |
| --- | --- |
| State first | stopped, stopping, shutting-down, terminated: CLEAR, inactive, with no metric read. pending: UNKNOWN |
| Full window (choice) | A running instance is judged only once it has been running for the whole Ec2ObservationHours. LaunchTime resets on every start, so an instance the framework stopped and someone restarted is judged over a fresh window, which is the REMEDIATED rule in Section 7. Under the window: UNKNOWN |
| Metric | GetMetricData, AWS/EC2 CPUUtilization, Average. Period is 300 s for windows up to 24 h (TEST) and 3600 s above that (STANDARD), and the mean of the periods is compared with CpuThreshold. Strictly below is MATCH |
| Missing data (choice) | No datapoints, or fewer than half the expected periods, gives UNKNOWN. A failed metric call also gives UNKNOWN for that instance |
| storage_class | instance-store root: instance-store. EBS root on a type with InstanceStorageSupported (the d families): local-nvme. Otherwise ebs |
| Extra attributes | instance_type, plus cpu_average when the metric was read. est_daily_cost_usd covers instance hours only (Section 10) |
| Clear-down | Every instance described in a clean region counts as seen. DETECTED records for instances no longer listed are resolved by reconcile_missing |
| Errors | A failed region is logged and skipped, and the run still succeeds. A failed state write is logged, the run finishes, then the invocation raises so the error alarm (Phase 3) fires. A lost conditional write is not an error |

Build-time setting: samconfig.toml deploys Profile=TEST during Phases 2 and 3, so live checks finish in one session. STANDARD is restored for the final deployment in Phase 4.

Unit tests: tests/test_scanner_ec2.py, 26 cases. They cover the positive and negative cases, clear-down, an instance stopped by hand, missing and sparse metrics, a failed region, a vanished instance, an excluded instance, a lost conditional write, and the instance-store and local-NVMe classification.

### 13.2 finops-scanner-ebs (Step 2.4)

Code in src/scanner_ebs/app.py. Same function settings as the EC2 scanner (256 MB, 120 s, its own role and its own 30-day log group). Extra environment variable: CONFIG_VOLUME_RULE=ec2-volume-inuse-check.

| Rule | Behaviour |
| --- | --- |
| MATCH | DescribeVolumes with the filter status=available, in every scanned region. Every returned volume matches. EbsGraceDays is applied by the remediator, not the scanner |
| CLEAR | Attached or deleted volumes aren't returned by the filtered call. reconcile_missing resolves their DETECTED records, in clean regions only |
| Config evidence | In the home region, when any volume is available, GetComplianceDetailsByConfigRule on ec2-volume-inuse-check. Each matching volume's COMPLIANT or NON_COMPLIANT result is stored as config_inuse_check. Evidence only: it never changes the result. If the rule is missing (the us-east-1 test deployment has no Config) or the call fails, the attribute is left out and config_evidence_unavailable is logged |
| Attributes | volume_type, size_gib, volume_created. est_daily_cost_usd = price per GB-month x size (gp3 baseline) |
| Account ID | Taken from the function's own ARN in the invocation context, because DescribeVolumes doesn't return an owner. No STS permission is needed |

Unit tests: tests/test_scanner_ebs.py, 14 cases. They cover a loose volume detected and an attached one not, attach then RESOLVED (M2), a deleted volume RESOLVED, detached again restarting first_seen, a us-east-1 volume detected from the home region (S6, M2), a failed region left untouched, an excluded volume, Config evidence in the home region only, a Config failure that keeps the detection, and evidence pagination.

### 13.3 finops-scanner-eip (Step 2.5)

Code in src/scanner_eip/app.py. Same function settings as the other scanners, with no extra environment variables.

| Rule | Behaviour |
| --- | --- |
| DNS first | Route 53 is global, so it is read once per run before the region loop: ListHostedZones (public and private), then ListResourceRecordSets for each zone. Every value of every A record is collected. Alias A records have no IP values and are skipped |
| MATCH | DescribeAddresses in every scanned region. No AssociationId means MATCH |
| CLEAR | An associated address gives CLEAR. A released address is no longer listed, so reconcile_missing resolves it in clean regions |
| dns_referenced | true when any A record value equals the address's public IP, with the matching names stored in dns_records. false otherwise. The remediator re-checks DNS live before any release (Phase 3) |
| Route 53 failure (choice) | Every address is UNKNOWN for that run and route53_lookup_failed is logged. A record must never claim dns_referenced=false when DNS was not checked, so detection pauses for one run rather than writing an unsafe value |
| Identity | ARN arn:aws:ec2:region:account:elastic-ip/<AllocationId>. The account ID comes from the function ARN. est_daily_cost_usd is the public IPv4 rate x 730 x 12 / 365 |

External DNS providers outside the account can't be checked from Route 53 (the plan's stated gap). That is why release stays behind approval by default.

Unit tests: tests/test_scanner_eip.py, 13 cases. They cover unassociated detected and associated not, associating then RESOLVED, a released address RESOLVED, an A record in a private hosted zone setting dns_referenced (S3n, M2), a Route 53 failure giving UNKNOWN with no records written, a us-east-1 address, a failed region, an excluded address, and the account ID taken from the context.

### 13.4 finops-scanner-rds (Step 2.6)

Code in src/scanner_rds/app.py. Same function settings as the other scanners. Environment: CPU_THRESHOLD, RDS_OBSERVATION_HOURS, RDS_RECHECK_HOURS (TEST forces both to 1).

| Rule | Behaviour |
| --- | --- |
| Status first | stopped, stopping, deleting: CLEAR, inactive, with no metric read. A deleted instance is no longer listed, so reconcile_missing resolves its DETECTED record. Any other status apart from available (starting, modifying, backing-up, creating ...): UNKNOWN |
| MATCH | available, maximum DatabaseConnections exactly 0 and average CPUUtilization strictly under CpuThreshold over the window. Both metrics come from one GetMetricData call (Maximum and Average, 300 s or 3600 s periods as for EC2) |
| Window | RdsObservationHours normally. The instance must have existed for the whole window (InstanceCreateTime), otherwise UNKNOWN |
| Missing data | No datapoints, or fewer than half the expected CPU periods: UNKNOWN (same rule as EC2) |
| Restart rule | The REMEDIATED rds-idle records are read once from status-index in the main thread before the region loop. When one of those instances is available again, the first run sets restarted_at (conditional write, once only) and returns UNKNOWN. Runs inside RdsRecheckHours of restarted_at return UNKNOWN. After that the instance is judged over the last RdsRecheckHours only. Idle: REMEDIATED to DETECTED with stop_cycles + 1, and restarted_at and alerted_at cleared. Busy: RESOLVED. A REMEDIATED instance that is still stopped stays REMEDIATED |
| Attributes | instance_class, engine, allocated_storage_gib, storage_type (used later for the escalation saving), cpu_average, max_connections, judged_over_hours. est_daily_cost_usd covers instance hours only. Storage keeps billing while stopped |

RdsEscalateAfterStops is not read by the scanner. The remediator compares stop_cycles with it (Phase 3).

Unit tests: tests/test_scanner_rds.py, 28 cases. They cover idle detected and busy not (connections or CPU), stopped and deleted resolving, transitional statuses, an instance younger than the window, missing or sparse metrics, the 168 h STANDARD window, the full restart path (restarted_at set once, waiting inside the re-check window, then DETECTED with stop_cycles 1), a restarted busy instance resolving, a framework-stopped instance that is still stopped staying REMEDIATED, the 24 h re-check window in STANDARD, a failed region, and an excluded database.

### 13.5 finops-scanner-tags (Step 2.7)

Code in src/scanner_tags/app.py. Same function settings as the other scanners. Environment: REQUIRED_TAG_KEY=CostCenter.

| Rule | Behaviour |
| --- | --- |
| Listing | Each service's own Describe call (DescribeInstances, DescribeVolumes, DescribeAddresses, DescribeDBInstances), so resources that never had any tag are found (R8). All four must succeed for the region to count as clean, so a partial listing never resolves anything |
| MATCH | CostCenter absent, or present with a blank value (choice). The key is case-sensitive, as in the Config REQUIRED_TAGS rule. Root volumes are ordinary volumes here, so S1r is scored on its own |
| CLEAR | CostCenter present with any non-blank value (including unassigned, the value the remediator applies) |
| Skipped | Terminated or shutting-down instances and deleting databases. reconcile_missing resolves their DETECTED records |
| Cost (choice) | est_daily_cost_usd = 0, because tagging removes no spend and so adds nothing to the R13 recovery rate. The resource's own daily cost is stored as untagged_daily_cost_usd (spend with no owner) for the digest and the reporter. RDS cost is instance plus storage |

Unit tests: tests/test_scanner_tags.py, 13 cases. They cover the tag rules (absent, blank, wrong case, present), the S5 shape across all four types plus the S1r root volume, tagging then RESOLVED, a terminated instance RESOLVED, an excluded resource, a failed region, and S1 recorded by both the EC2 and tag scanners as two records (D7 end to end).

### 13.6 finops-common 1.1.0: remediation helpers (Phase 3, Step 3.3)

Phase 3 adds to the layer without changing what the scanners do. The transition table is unchanged (23 pairs).

| Module | Addition |
| --- | --- |
| constants | Modes (DRY_RUN, APPROVAL, ACTIVE), safety profiles (LAB, PRODUCTION, FULL), planned actions (stop, tag, snapshot-and-delete, release, alert-only) and gates (none, approval, auto) |
| settings | MODE (default DRY_RUN, R1), SAFETY_PROFILE (default LAB), ALLOW_AUTO_DESTRUCTIVE (default false), validated like the others. ebs_grace and eip_grace (days, or 1 hour under TEST), approval_ttl (72 hours, or 1 hour under TEST: D8), claim_lease (15 minutes), claim_delay(waste_type) and reject_hold(waste_type) |
| plans | plan_action(): Section 8 as a pure function. needs_alert() and is_due(): the alert and claim conditions of a scheduled run |
| state | mark_alerted(), claim() and sweep() on StateStore, all through the existing conditional transition() |

How the remediation helpers apply the plan. Where the plan doesn't say, the choice is marked as such.

| Rule | Behaviour |
| --- | --- |
| Gate | Every planned action gets a gate: none (alert only, never claimed), approval (claim, re-check, request) or auto (claim, re-check, act). In DRY_RUN every gate is none, but the action still names what would follow, so the digest and the audit record can show it |
| Mode table | Section 8 row by row. Instance-store roots and DNS-referenced addresses are alert only in every mode. A local-NVMe stop and the RDS escalation always need approval. ACTIVE runs delete and release on its own only with AllowAutoDestructive=true. Tagging runs at once in APPROVAL and ACTIVE |
| SafetyProfile | PRODUCTION turns every delete and release into alert only, in every mode, because the role has no such permission. Under LAB, once the live re-check has read the tags, a destructive action on a resource without finops-test=true also becomes alert only (choice), so no approval request is sent for an action the role would refuse |
| Alert timing (Step 3.1 reading) | A DETECTED record with no alerted_at is alerted on the next run. For EC2 and RDS, the threshold is already applied by the scanner (MATCH only after the observation window). EBS, EIP and untagged findings are alerted at once |
| Claim timing (Step 3.1 reading) | claim_delay: EBS and EIP wait their grace period from first_seen, so their approval request goes out only after grace. EC2, RDS and untagged findings have no extra wait |
| Rejection hold (choice) | reject_hold, the "type's grace period" in Section 7: EBS and EIP use their grace period, EC2 and RDS their observation window. Untagged findings never go through approval |
| mark_alerted | DETECTED to DETECTED, setting alerted_at, conditioned on status and attribute_not_exists(alerted_at). Two concurrent runs can't alert the same finding twice |
| claim | DETECTED to IN_PROGRESS with claimed_at, also conditioned on rejected_until being absent or past |
| sweep | IN_PROGRESS with claimed_at older than 15 minutes, REJECTED past rejected_until, and PENDING_APPROVAL that has expired or whose token is gone from finops-approvals return to DETECTED. Each write is also conditioned on the attribute that made it due (claimed_at, rejected_until or approval_token), so a record refreshed in between is left alone. PENDING_APPROVAL loses approval_token and approval_expires_at. A failed token lookup skips the record and logs it; an error never resets anything. SNAPSHOT_PENDING is not swept, because step 5 handles every such record on every run |
| REJECTED to DETECTED (choice) | alerted_at is kept, because Section 7 clears it on three other transitions only. The finding is not alerted again, but a new approval request goes out once it is due. rejected_until is kept as history; claim() only checks that it has passed |

Unit tests: tests/test_common_settings.py (26 cases), tests/test_common_plans.py (32) and tests/test_common_state_remediator.py (15). They cover every cell of the Section 8 table, PRODUCTION and LAB behaviour, the TEST and STANDARD grace periods, the D8 link lifetime, a concurrent alert and a concurrent claim (one wins), a claim during a rejection, the 15-minute lease, a renewed lease left alone, rejection end, approval expiry, a missing token, and a failed token lookup that resets nothing.

### 13.7 finops-remediator, schedules and alarms (Phase 3, Step 3.4: DRY_RUN)

Code in src/remediator/app.py. Settings: 256 MB, 300 s (plan), python3.12 arm64, layer finops-common, role RemediatorRole, log group /aws/lambda/finops-remediator (30 days, created by the stack). Environment: MODE, SAFETY_PROFILE, ALLOW_AUTO_DESTRUCTIVE, the seven threshold parameters, ALERTS_TOPIC_ARN, AUDIT_BUCKET and REPORTS_BUCKET (all three imported from the foundation).

| Step of a scheduled run | Behaviour in Step 3.4 |
| --- | --- |
| 1 Sweep | StateStore.sweep() with the 15-minute lease. The finops-approvals token check is passed in from Step 3.5. Each record it resets gets a findings line and an audit record (action sweep-reset) |
| 2 Alert | Every DETECTED record with no alerted_at is marked with mark_alerted(). Only records this run won go into one digest email to finops-alerts, in every mode. Each entry shows resource ID, waste type, region, estimated monthly cost, mode and the action that would follow, with the reason and any warning. If the publish fails, this run's alerted_at values are removed again (conditional on the value it wrote) and the run fails, so the next run alerts them |
| 3-5 Claim, act, finish | Not built yet. A deploy with Mode=APPROVAL or ACTIVE still alerts, logs mode_not_built and acts on nothing (choice: a half-built path can never touch a resource). An event from the approval handler is refused |
| 6 Record | One JSON Lines file per run, always written, even when empty: findings/year=/month=/day=/run-<UTC time>-<run id>.jsonl. One JSON audit record per decision: remediation-audit/year=/month=/day=/<UTC time>-<run id>-<n>-<resource id>-<waste type>.json |

| Item | Choice |
| --- | --- |
| Findings line | run_id, timestamp, resource_arn, resource_id, waste_type, region, status_before, status_after, action, planned_action, gate, mode, safety_profile, est_monthly_cost_usd, est_monthly_saving_usd. Saving is 0 until an action has removed the waste (R13) |
| Audit record | The same decision fields plus actor (finops-remediator), trigger (schedule), profile, live_recheck (null: nothing is re-checked in DRY_RUN), before and after status, snapshot_id and a note. DRY_RUN decisions are recorded as action alert-only with planned_action set, which is what the IR's dry-run test reads |
| Monthly cost | est_daily_cost_usd x 365 / 12 (prices.monthly_from_daily). For untagged findings the resource's own untagged_daily_cost_usd is shown, since the finding itself saves nothing |
| Digest subject | "[finops] N new finding(s) - <MODE> (<SafetyProfile>)", kept to 99 UTF-8 bytes by sns_subject() (finops-common 1.4.0, Section 13.13; until then cut with [:100]) |

Schedules (AWS::Scheduler::Schedule, framework stack): finops-scan-ec2, -ebs, -eip, -rds, -tags and finops-remediate. Timezone Asia/Kuala_Lumpur, flexible time window off. STANDARD: scanners cron(0 1 * * ? *), remediator cron(30 1 * * ? *). TEST: scanners cron(0 * * * ? *), remediator cron(15 * * * ? *). Input {"source": "schedule"}. The schedules use their own execution role (SchedulerRole, Section 9.1), which the service requires.

| Retry setting (choice) | Value | Why |
| --- | --- | --- |
| Scheduler RetryPolicy | 2 attempts, events older than 900 s dropped | Retries only when the invoke call itself fails (for example throttling). Dropping after 15 minutes stops a late scanner run from landing after the remediator |
| Lambda EventInvokeConfig on all six scheduled functions | MaximumRetryAttempts 0 | Scheduler invokes asynchronously, and Lambda would otherwise rerun a failed run twice. The next scheduled run is the retry, and the error alarm counts one failure per failed run |

Alarms: finops-remediator-errors (AWS/Lambda Errors for finops-remediator, Sum over 300 s greater than 0) and finops-scanners-errors (metric math SUM(FILL(METRICS(), 0)) over the five scanners' Errors). Both notify finops-alerts and treat missing data as not breaching. Together they use 6 alarm metrics, inside the 10 free.

Unit tests: tests/test_remediator.py, 18 cases. They cover the M3 DRY_RUN checks in moto: a finding reaches the digest once and not again on the next run; a finding that resolves and comes back is alerted again; two runs at once alert each finding once; every run writes a findings file, even an empty one; the findings line and audit record fields; a failed publish undoes alerted_at; DRY_RUN never claims a due finding; EXCLUDED and RESOLVED records are not alerted; the sweep resets a 15-minute-old claim and records it; APPROVAL and ACTIVE alert but act on nothing until Steps 3.5 and 3.6.

### 13.8 Approval tokens, finops-approvals and the live re-check (Phase 3, Step 3.5a)

finops-common 1.2.0 adds tokens and approvals. The remediator gains recheck.py. Nothing here acts on a resource.

| Item | Behaviour |
| --- | --- |
| Token | secrets.token_urlsafe(24): 32 URL-safe characters, 192 random bits. Signature: HMAC-SHA256 of the token with finops/approval-signing-key, base64url without padding. The link is <function URL>/?t=<token>&s=<signature>. verify() uses a constant-time compare and treats empty input as invalid |
| Signing key | Read once per container from Secrets Manager and cached. The remediator reads it to sign, the approval handler to verify. Never edited, so links already sent stay valid |
| finops-approvals table | Framework stack, on-demand, partition key token, no Retain. Attributes resource_arn, waste_type (D7), action, expires_at (epoch seconds, also the TTL attribute), expires_at_iso, created_at, used. TTL is housekeeping only. Losing the table in M4 is safe because the sweep resets any PENDING_APPROVAL record whose token is gone |
| create | PutItem with attribute_not_exists(token), used = false |
| consume | UpdateItem SET used = true, used_at, conditioned on attribute_exists(token) AND used = false AND expires_at > now. On a failed condition the item is read again to report already-used, expired or missing. Only a consumed token can reach the remediator, so a second click or a late click changes nothing |
| Re-check results | The scanners' rules (Sections 13.1-13.5) run against one resource just before any action. MATCH lets the action or request go ahead. CLEAR resolves the record. UNKNOWN returns it to DETECTED with no action |
| Re-check per type | ebs-unattached: still available. eip-unassociated: still no AssociationId, Route 53 read again for an A record (a failed read is UNKNOWN, because the address can't be shown to be unreferenced). ec2-idle: running, average CPU under threshold over Ec2ObservationHours with at least half the periods present. rds-idle: available, 0 connections and CPU under threshold over RdsObservationHours, or RdsRecheckHours once stop_cycles > 0. untagged: CostCenter still absent or blank |
| Errors (choice) | A not-found error is CLEAR (the resource is gone). Any other AWS error, a transitional state, or missing metrics is UNKNOWN |
| Exclusion (choice) | A resource found tagged finops-exclude=true at re-check time is UNKNOWN: no action, and the next scan records it as EXCLUDED. The role's explicit deny is the second guard |
| Test tag | The re-check returns the resource's live tags, so plan_action() can apply the LAB rule (Section 13.6) |

Unit tests: tests/test_common_tokens.py (10 cases), tests/test_common_approvals.py (5) and tests/test_remediator_recheck.py (26). The approvals test table is built from template.yaml's own ApprovalsTable definition. They cover signing and tampering, a link round trip, key caching, a double consume, an expired consume, an unknown token, and for each waste type MATCH, CLEAR and UNKNOWN, including metrics withheld (the M3 UNKNOWN check), an attached volume (the M3 attach-then-approve check), a DNS-referenced address, a failed Route 53 read, the RdsRecheckHours window after a stop, and a resource that became excluded.

### 13.9 APPROVAL path and finops-approval-handler (Phase 3, Step 3.5b)

Steps 3 and 4 of a scheduled run, and the decision run, in src/remediator/app.py. Nothing in this step changes a resource: the actions arrive in Step 3.6.

| Step | Behaviour |
| --- | --- |
| Claim | Mode APPROVAL only (ACTIVE is refused with mode_not_built until Step 3.6). Each DETECTED record whose planned action has gate approval and is_due() is moved to IN_PROGRESS with claim(). Findings with gate auto (tagging) are skipped and logged as auto_actions_not_built until Step 3.6 |
| Re-check | live.recheck() (Section 13.8). CLEAR: IN_PROGRESS to RESOLVED, consecutive_hits 0. UNKNOWN: back to DETECTED, nothing done. MATCH: plan_action() again with the live tags and the live dns_referenced |
| Alert-only at re-check (choice) | If the live result turns the action into alert-only (LAB and no finops-test=true, or an A record now points at the address), the record returns to DETECTED with hold_until = now + reject_hold(waste type) and hold_reason. is_due() skips it until the hold passes, so it isn't claimed and re-checked every hour |
| Request order (choice) | Token into finops-approvals, approval email to finops-approvals, then one state write IN_PROGRESS to PENDING_APPROVAL setting approval_token and approval_expires_at (now + 72 h, or 1 h under TEST: D8). Emailing before the state write means a failed email leaves no record waiting on a link nobody received: the claim is given back (DETECTED) and the run fails, so the error alarm fires. If the state write loses its lease instead, the link is refused later, because the record doesn't carry the token |
| Approval email | Subject "[finops] Approval needed: <action> <resource id>". Resource, waste type, region, action, reason, re-check result, estimated monthly cost, mode and safety profile, any warning, the link, and its expiry. It says that opening the link changes nothing and that the resource is re-checked again before any action. Sent to finops-approvals only, never to finops-alerts or Slack |
| Decision run | Event {"source": "approval-handler", "token", "decision"}. Refused unless the token exists, is marked used (consumed by the handler), and the record is PENDING_APPROVAL with the same approval_token. Reject: PENDING_APPROVAL to REJECTED, rejected_until = now + reject_hold, token attributes removed. Approve: PENDING_APPROVAL to IN_PROGRESS with claimed_at, then the same re-check. Both writes are also conditioned on approval_token = the token. A refused decision on an existing record is audited as decision-ignored |
| Records | Decision runs write decision-<time>-<run id>.jsonl under findings/ and their audit records with trigger approval-handler. No digest |

finops-approval-handler (src/approval_handler/app.py): 128 MB, 10 s, python3.12 arm64, layer finops-common, role ApprovalHandlerRole, log group /aws/lambda/finops-approval-handler (30 days). Function URL with AuthType NONE through SAM FunctionUrlConfig. SAM adds both resource-policy statements AWS now requires for a public URL: lambda:InvokeFunctionUrl with FunctionUrlAuthType NONE, and lambda:InvokeFunction with InvokedViaFunctionUrl true. Environment: APPROVALS_TABLE, SIGNING_KEY_SECRET_ARN, REMEDIATOR_FUNCTION.

| Request | Response |
| --- | --- |
| GET with a valid signature | 200 confirmation page: resource, waste type, action, expiry and ARN, with Approve and Reject buttons that POST the token, signature and decision. Changes nothing |
| GET or POST with a bad or missing signature | 403. Nothing read beyond the signature check |
| Valid signature, unknown token | 404. The framework may have been redeployed; a new request follows when the finding is due |
| Token already used | 409 "Already decided" |
| Past expires_at | 410 "This link has expired". Nothing changed |
| POST approve or reject | consume() flips used once; then the remediator is invoked asynchronously (InvocationType Event) and the page says what happens next. If the invoke fails, 502: the token is spent, nothing changed, and the sweep resets the record when the link expires |
| POST with any other decision | 400, token not consumed |
| Any other method | 405 |

Every page is static HTML with escaped values, no scripts or external resources, and headers Cache-Control no-store, Referrer-Policy no-referrer, X-Frame-Options DENY and X-Content-Type-Options nosniff. The token stays out of the Referer header. Logs carry only the first 6 characters of a token.

Unit tests: tests/test_remediator_approval.py (19 cases) and tests/test_approval_handler.py (16). They cover: a signed request and its email; DRY_RUN never requesting; grace; re-check CLEAR, UNKNOWN and alert-only with the hold; a DNS-referenced address; a failed request; timeout then a fresh request; a deleted token; reject and its hold; approve after the volume was attached (RESOLVED, no action); refused decisions; GET changes nothing; bad signatures; unknown, used and expired tokens; double click; late click; base64 bodies; invoke failure; HTML escaping.

### 13.10 Actions and ACTIVE mode (Phase 3, Step 3.6)

finops-common 1.3.0 adds the saving formulas to prices. The remediator gains src/remediator/actions.py, which holds every write call the framework makes. Each executor runs only after the live re-check returned MATCH and plan_action() (Section 8) allowed the action, and it returns one outcome: the status the record moves to, the resource state after the call, the API call with its request ID, the snapshot ID and the monthly saving. The remediator role is unchanged: Section 9.1 already lists every permission used here.

| Planned action | Waste type | Call | Record after |
| --- | --- | --- | --- |
| tag | untagged | ec2:CreateTags (instance, volume, Elastic IP) or rds:AddTagsToResource, CostCenter=unassigned | REMEDIATED, saving 0 |
| stop | ec2-idle | ec2:StopInstances. Refused for an instance-store root (hard-coded, a second guard behind plan_action) | REMEDIATED, saving = instance hours |
| stop | rds-idle | rds:StopDBInstance | REMEDIATED, saving = instance hours |
| release | eip-unassociated | ec2:ReleaseAddress. Refused if the live re-check or the record shows dns_referenced | REMEDIATED, saving = public IPv4 charge |
| snapshot-and-delete | ebs-unattached | ec2:CreateSnapshot with TagSpecifications: the volume's live tags minus every key starting with aws: | SNAPSHOT_PENDING with snapshot_id, snapshot_started_at and claimed_at |
| snapshot-and-delete | rds-idle (escalation) | rds:DeleteDBInstance with SkipFinalSnapshot=false and FinalDBSnapshotIdentifier finops-final-<db>-<UTC time>. CopyTagsToSnapshot on the scenario database carries finops-test=true to the final snapshot. RDS lists rds:CreateDBSnapshot and rds:AddTagsToResource as dependent actions of DeleteDBInstance, and the role already holds both | REMEDIATED with snapshot_id = the final snapshot, saving = instance + storage - final snapshot |

Step 5 of a scheduled run, for each SNAPSHOT_PENDING record:

| Rule | Behaviour |
| --- | --- |
| Claim | claimed_at is refreshed with a conditional write on the value just read, so two runs at once can't both delete. A snapshot started in the same run is skipped, so the delete always happens on a later run, as Section 8 says |
| DRY_RUN | Nothing is finished. The record waits in SNAPSHOT_PENDING until the mode changes |
| Snapshot pending | Left for the next run (claim refreshed) |
| Snapshot error, or snapshot gone | FAILED, failure_count + 1, alert. The volume is kept |
| Snapshot completed | Live re-check of the volume. Still available and still allowed by plan_action with the live tags: ec2:DeleteVolume, then REMEDIATED with saving = volume storage - snapshot storage. Attached or gone (CLEAR): RESOLVED, snapshot kept. Now tagged finops-exclude=true (choice): RESOLVED, snapshot kept, nothing deleted. Any other UNKNOWN, or plan_action no longer allowing the delete (for example SafetyProfile changed to PRODUCTION): left SNAPSHOT_PENDING and logged as delete_held |

| Rule | Choice |
| --- | --- |
| State write | One conditional UpdateItem per outcome. REMEDIATED stores action_taken, remediated_at and est_monthly_saving_usd, so the reporter (Phase 4) can add savings up from the state table. FAILED stores last_error and failed_at and adds 1 to failure_count |
| Not found during the action | The resource went away between the re-check and the call: RESOLVED, nothing else done |
| Other AWS error | FAILED with an alert email "[finops] Action failed: <action> <resource id>" to finops-alerts. At failure_count 1 the email says the scanner returns the record for one retry; at 2 it says the record is held until reset by hand. The run itself succeeds, because the alert is the notice. If the alert can't be sent, the run fails so the error alarm fires |
| Lost state write after an action | If the record no longer shows the claim after an AWS write succeeded, the run fails (state_write_lost_after_action) so the error alarm fires. This is the one skipped conditional write treated as an error, because the resource and the record now disagree |
| ACTIVE | Gate auto actions (stop, tag, and delete or release only with AllowAutoDestructive=true) are claimed and run in the same run that alerts them. Delete and release otherwise go through approval, and an RDS deletion and a local-NVMe stop always do |
| Findings line | est_monthly_saving_usd is the saving on a REMEDIATED line, 0 on every other line, and null when the price table has no entry. snapshot_id added |
| Audit record | before and after now also hold the resource state (re-check facts before, call result after), plus api_calls (call name and request ID, to find the CloudTrail event), snapshot_id, error and est_monthly_saving_usd |

Saving formulas (Section 10), rounded to 4 places and never negative: stop = est_daily_cost_usd x 365 / 12 (instance hours only); EBS delete = gp3 price x size - snapshot price x size (1 GiB gp3 in Singapore: 0.096 - 0.050 = 0.046); release = 0.005 x 730 = 3.65; RDS delete = instance x 730 + storage x size - backup price x size (db.t4g.micro PostgreSQL, 20 GB gp2 in Singapore: 18.25 + 2.76 - 1.90 = 19.11).

Unit tests: tests/test_remediator_actions.py (34 cases, real moto resources for every write call) and 4 new cases in tests/test_common_prices.py. They cover the M3 snapshot check (delete only after completed, snapshot tags with finops-test=true and no aws: keys), a snapshot started in the same run, pending, error and missing snapshots, a volume reattached after its snapshot, DRY_RUN holding a pending delete, an exclusion added after the snapshot, two runs finishing one snapshot, ACTIVE with AllowAutoDestructive=false still requesting approval for the volume and the Elastic IP, release after approval, a DNS reference found at action time, an ACTIVE stop, a stop only after approval in APPROVAL, local NVMe and instance-store roots, an excluded volume in ACTIVE, PRODUCTION with no delete attempt, tagging on all four resource types, an RDS stop, the RDS escalation in APPROVAL and ACTIVE with its final snapshot, FAILED with its alert and the one retry, a failed alert, a resource gone at action time, a lost state write, and the audit trail for every action.

### 13.11 finops-anomaly-processor (Phase 3, Step 3.7)

Code in src/anomaly_processor/app.py. Settings: 128 MB, 30 s, python3.12 arm64, layer finops-common (logger and time helpers only; the layer is unchanged at 1.3.0), role AnomalyProcessorRole, log group /aws/lambda/finops-anomaly-processor (30 days, created by the stack). Environment: ALERTS_TOPIC_ARN and REPORTS_BUCKET, both imported from the foundation. Subscribed to finops-anomaly-raw through a SAM SNS event, which creates the Lambda subscription and an invoke permission for sns.amazonaws.com limited to that topic. Both live in the framework stack, so an M4 redeploy recreates them; a Lambda subscription needs no confirmation. The framework takes no action on an anomaly, and an anomaly's dollar impact is never counted as a saving (R13).

Message format: the example on AWS's "Getting started with AWS Cost Anomaly Detection" page. The SNS Message is a JSON object (accountId, anomalyId, anomalyStartDate, anomalyEndDate, anomalyScore, dimensionKey, dimensionalValue, impact, monitorArn, rootCauses, subscriptionId, subscriptionName, anomalyDetailsLink). AWS documents no Subject, no field types and no optional fields, and says alerts repeat while an anomaly continues over the threshold. SNS receives individual alerts only.

| Normalised field | AWS source | When missing |
| --- | --- | --- |
| service | service of the top root cause (largest impact.contribution) | dimensionalValue when dimensionKey.key is SERVICE or absent, with a warning; otherwise "unknown" |
| region | region of the top root cause, as AWS sends it | "unknown" |
| root_cause | One line: "<service> in <region>, usage type <usageType>, account <linkedAccount> (<linkedAccountName>)" | "not given by AWS" |
| root_causes | Every entry, largest contribution first; entries without a contribution keep their order, last | [] |
| impact_usd | impact.totalImpact (actual minus expected) | null, shown as "unknown" |
| actual_spend_usd, expected_spend_usd, impact_pct, max_daily_impact_usd | impact.totalActualSpend, totalExpectedSpend, totalImpactPercentage, maxImpact | null |
| Context | anomaly_id, account_id, monitor_arn, subscription_id, subscription_name, anomaly_start_date, anomaly_end_date, dimension_key, dimensional_value, score_current, score_max, details_link | null |

Numbers sent as strings are converted. A value that is not a finite number (text, true/false, NaN) becomes null and is named in warnings. Amounts are labelled USD, the account's billing currency; AWS does not state the currency in the message.

| Item | Choice |
| --- | --- |
| S3 key | anomalies/year=/month=/day=/anomaly-<UTC time>-<anomalyId>-<SNS MessageId>.json, the full MessageId. The year=/month=/day= partitions and the time are UTC, like findings/ and remediation-audit/, not Malaysia time: the live sample published at 04:24 MYT on 2026-11-28 landed under day=27 (20:24:09Z). Date and time come from the SNS Timestamp, so a Lambda retry (even one after midnight) overwrites the same key and the versioned bucket keeps both versions. Characters outside A-Z a-z 0-9 . _ - become _ in the key only |
| Record | One JSON object on one line (readable as JSON Lines): record_type anomaly, schema_version 1, processed_at, sns_message_id, sns_timestamp, sns_topic_arn, sns_subject, the fields above, usage_type and linked_account of the top cause, warnings, and raw_message (the text exactly as received, so a record can be re-read if the mapping changes) |
| Repeat alerts | Every notification is stored and emailed. A repeat for the same anomaly has a new MessageId, so it is a separate record and the history shows how the anomaly grew. Phase 4 counts anomalies by anomaly_id |
| Email | To finops-alerts. Subject "[finops] Cost anomaly: USD <impact> above expected - <service> (<region>)" ("below expected" for a negative impact, "unknown amount" when impact is missing). SNS requires a subject "less than 100 characters long" and doesn't say whether it counts characters or bytes, so the subject is kept to 99 UTF-8 bytes. Only the service name is shortened, ending in "…" with no dangling space or dash, so the subject always ends with the full "(<region>)"; a region text over 30 bytes is shortened the same way. The record keeps the full names. Body: service, region, root cause, dollar impact with actual, expected and percentage, largest daily impact, period ("ongoing" with no end date), score, every root cause with its contribution, any warnings, anomaly ID, monitor, subscription, AWS console link, the S3 location, and a line that the framework takes no action on anomalies. Slack (Step 3.8) receives it through finops-alerts |
| Order | S3 write, then the email, so an email never points at a missing file |
| Unreadable message | Not JSON, not a JSON object, or no anomalyId: an anomaly-unparsed record (reason, SNS IDs, raw_message) at anomalies/year=/month=/day=/unparsed-<UTC time>-<MessageId>.json, and an email "[finops] Unreadable cost anomaly message" with the reason, the MessageId, the S3 location and the first 1,000 characters. No exception: a retry cannot fix it, and the email is the notice. The parser is strict JSON (the AWS page's own example has two trailing commas; a real message that failed would land here with its text kept) |
| Partly missing fields | Normal record and email with null or "unknown" values and a warnings list |
| Event not from SNS | Logged as event_not_sns, nothing written or sent |
| S3 or SNS failure | Raised. EventInvokeConfig MaximumRetryAttempts 2 (choice: the scheduled functions use 0 because their next run is the retry; an event-driven function has none). Each failed attempt counts in the alarm below |
| Alarm (design choice, not in the plan's alarm list) | finops-anomaly-processor-errors: AWS/Lambda Errors for finops-anomaly-processor, Sum over 300 s greater than 0, to finops-alerts, missing data not breaching. Without it a failed anomaly would show only in the log. 7 of the 10 free alarm metrics; the reporter and Slack notifier would bring it to 9 |

The role is unchanged except for D4: OwnLogGroup now names !GetAtt AnomalyProcessorLogGroup.Arn instead of the fixed-name ARN. The D4 switch changed no permission: the deployed policy (get-role-policy after the 2026-11-28 04:09 MYT deploy) still allows logs:CreateLogStream and logs:PutLogEvents on arn:aws:logs:ap-southeast-1:048792022733:log-group:/aws/lambda/finops-anomaly-processor:*, the same ARN the fixed name built, beside WriteAnomalies and PublishAlerts as before. The changeset showed AnomalyProcessorRole as Modify with Replacement False, and the Section 9 matrix cases are unchanged.

Live check (D9): scenarios/anomaly-sample.json, the documented format with this account's ID, the real monitor ARN, anomalyId finops-test-m3-0001 and subscriptionName finops-m3-sample, published to finops-anomaly-raw. chai-admin can publish because the topic is in the same account; the topic policy only adds the costalerts.amazonaws.com allow and is not changed.

Live result (2026-11-28 04:24 MYT, M3 check passed under D9): the sample was published with MessageId 660c2bb1-883d-5df4-a307-483261143bc5. One invocation (Invocations 1, Errors 0, Throttles 0, AsyncEventsDropped 0; one START line, no retry), 2,687 ms, 95 of 128 MB. One object, one version: anomalies/year=2026/month=11/day=27/anomaly-20261127T202409Z-finops-test-m3-0001-660c2bb1-883d-5df4-a307-483261143bc5.json (2,971 bytes), every field mapped and warnings empty. The email arrived with the subject "[finops] Cost anomaly: USD 2.40 above expected - Amazon Elastic Compute Cloud… (ap-southeast-1)". finops-anomaly-processor-errors stayed OK. Wiring: the finops-anomaly-raw Lambda subscription, the sns.amazonaws.com invoke permission limited to that topic, retries 2, log group 30 days. Evidence: docs/evidence/anomaly-m3-20261128-0424.md.

Unit tests: tests/test_anomaly_processor.py (56 cases, moto S3, SNS and SQS). They cover: AWS's documented example field by field; the email subject and body; root causes sorted by contribution; no, missing or malformed root causes falling back to dimensionalValue; a non-service monitor; missing impact; numbers as strings and bad numbers; a negative impact; the subject limit (service shortened with "…", region kept, 99 bytes even with 2-byte characters, a long region text, and shorten() edge cases); the raw message kept exactly; seven kinds of unreadable message (including the docs' trailing-comma text) stored and reported without raising; the 1,000-character quote; six events not from SNS; an S3 failure with no email; a publish failure and the retry overwriting the same key; the date folder from the SNS Timestamp after midnight; an unreadable SNS Timestamp; repeat alerts for one anomaly; several records in one event; unsafe characters in IDs; the handler's environment; the live-check sample file; and the template's function, subscription, log group, role and alarm.

### 13.12 Slack notifier and webhook secret (Phase 3, Step 3.8: design approved 2026-11-28, built and deployed 2026-11-29, live checks passed 2026-11-30)

Two facts from SAM CLI shape the design. They were read in the SAM CLI source (samcli/commands/deploy/deploy_context.py merge_parameters, samcli/lib/deploy/deployer.py) and confirmed for the local version, 1.171.0. First, for every template parameter missing from parameter_overrides, sam deploy sends UsePreviousValue=true, and drops it when the stack doesn't have that parameter yet, so the template default applies. Second, a --parameter-overrides on the command line replaces samconfig's whole string rather than adding to it. SAM's deploy summary prints NoEcho values masked, and CloudFormation's CloudTrail entries record parameter key names only, not values (CloudFormation User Guide, Logging CloudFormation API calls with CloudTrail).

| Part | Design |
| --- | --- |
| Foundation parameters | EnableSlack (true or false, default false). SlackWebhookUrl: NoEcho, default empty, AllowedPattern `^$\|^https://hooks\.slack\.com/services/[A-Za-z0-9/_-]+$`, so a typo is caught without the value being echoed |
| Foundation rule | SlackWebhookRequired: when EnableSlack=true, SlackWebhookUrl must not be empty (the plan's Rule) |
| Foundation secret | finops/slack-webhook, condition SlackEnabled, SecretString from SlackWebhookUrl. No Retain policy, unlike the signing key: the URL can always be supplied again, and an orphaned copy would keep a live credential. Separate from finops/approval-signing-key, so setting it never changes approval links |
| Foundation output | SlackWebhookSecretArn, conditional, exported as finops-foundation-SlackWebhookSecretArn |
| deploy.sh | SLACK_WEBHOOK_URL set: check its format without printing it, read the foundation parameter_overrides from samconfig.toml with tomllib, and pass those pairs plus SlackWebhookUrl on the command line, one plain Key=Value argument each (as built; see the implementation notes below). Unset: plain sam deploy, so SAM's UsePreviousValue keeps the stored value; the script never reads the secret. Run from Git Bash with `read -rs` and DEPLOY_CONFIRM=true, which shows each changeset and asks before executing |
| samconfig.toml | EnableSlack="true" in both stacks. The URL never goes in the file; deploy.sh already refuses to deploy if SlackWebhookUrl appears there |
| Framework function | finops-slack-notifier: python3.12, arm64, 128 MB, 15 s, common layer, 2 async retries, environment SLACK_SECRET_ARN (imported), SNS event on finops-alerts. Log group /aws/lambda/finops-slack-notifier, 30 days |
| Framework role | SlackNotifierRole's ReadSlackWebhook moves from the finops/slack-webhook-?????? pattern to the exact imported ARN, and OwnLogGroup to !GetAtt of the log group (closes the Slack part of D4) |
| Alarm (design choice, not in the plan's alarm list) | finops-slack-notifier-errors, same shape as the other three, to finops-alerts (the fourth alarm: 8 of the 10 free alarm metrics). It cannot loop: CloudWatch notifies only on a state change, so a Slack outage gives one alarm email |
| Formatting | Subject as a bold header and as the fallback text; Message in a code block. CloudWatch alarm JSON (detected by AlarmName) shown as name, new state, reason and time. `& < >` escaped; body split into blocks of at most 2,900 characters (Slack limit 3,000), at most 45 blocks, then cut with a note that the full text is in the email |
| Approval links | Never in Slack. They go only to finops-approvals, which the notifier is not subscribed to; the digest and failure alert carry ARNs, not links. Second guard: any https://...lambda-url.<region>.on.aws... text is replaced with "[approval link removed: approval links are sent by email only]" |
| Secret use | Read once and cached for 5 minutes. POST with a 5 s timeout; success is HTTP 200 with body ok, anything else raises (retries, then the alarm). The URL is never logged; errors carry the HTTP status or error class only |

Expected changesets: foundation 1 Add (SlackWebhookSecret), nothing else; framework 7 Adds (SlackNotifierRole, which exists only when EnableSlack=true, its log group, the function, the SNS subscription, the invoke permission, the EventInvokeConfig and the alarm), no Modify.

Tests as built: tests/test_slack_notifier.py, 56 cases including parametrised ones (472 in the suite); planned as about 25 cases (plain text and alarm JSON, escaping, splitting and truncation, link redaction, missing subject, unicode, secret cache and expiry, Slack non-ok and timeout with no URL in the error or the log). scripts/iam_matrix.py: SlackNotifier cases on the exact ARN (read from the foundation export), a denied look-alike with the same name and another 6-character suffix, and a denied case for the signing key; 322 cases, re-run under LAB 2026-11-30 14:33 MYT: 322 passed.

Live checks (M3 exit line): the anomaly sample re-published reaches the email and Slack in the same form; approval links still work, shown by the signing key's describe-secret metadata (LastChangedDate 2026-11-20T15:40:37.336+08:00, version 794efe85-aa0c-e157-b9cf-f401a5c69a78 before the change) and one live approval on a scenario loose volume, whose request does not appear in Slack; a redeploy from a new Git Bash without the variable reports no foundation change and leaves the secret's LastChangedDate and version unchanged.

Implementation notes, not deviations: the plan's "passes back the current value" is done by SAM's UsePreviousValue rather than by deploy.sh reading the secret; the secret has no Retain policy; the alarm is outside the plan's list.

Results (Step 3.8, evidence in docs/evidence/slack-m3-20261130.md): changesets exactly as expected (foundation 1 Add, framework 7 Adds, no Modify); the anomaly sample and a digest arrived in email and Slack with identical text; an approval request for a test volume reached email only (0 notifier events), and approving it snapshotted then deleted the volume with the signing key unchanged; a redeploy from a new Git Bash without the variable reported no changes and left the secret's LastChangedDate and version unchanged; IAM matrix 322/322 under LAB.

Further implementation notes from the build (2026-11-29/30):

- deploy.sh argument passing under Git Bash. On Windows, sam is sam.cmd, run by cmd.exe. Git Bash puts quotes around any argument holding a space, a quote or a carriage return, and with more than two quote characters on the line cmd.exe strips the outer pair and splits "C:\Program Files", giving "'C:\Program' is not recognized". The first build passed samconfig's whole override string as one quoted argument; the second passed one Key=Value per argument, but Windows Python's text output ended each line with \r\n, and the \r survived (a `bash -x` trace showed `$'AlertEmail=...\r'`). As built: Python writes raw bytes, `tr -d '\r'` removes any carriage return left, and each pair must match `^[A-Za-z0-9]+=[A-Za-z0-9@._:/+-]+$` before SAM runs, so a value that cannot travel as one plain argument stops the deploy with an error. The same arguments typed at the prompt had worked, which isolated the cause to the script. No change to what reaches CloudFormation.
- Test data never contains a webhook-shaped string. GitHub push protection rejected a commit whose test file held a made-up URL with the exact shape of a Slack incoming webhook. The fake value is now built from separate string pieces in tests/test_slack_notifier.py; the unpushed commits were redone, so no such string is in the repository history.
- Open issue 23 (the remediator's subject length) was kept out of Step 3.8 on purpose: it changes the remediator or the layer, which would have added Modify rows and hidden the clean 7 Adds / 0 Modify check. Done on 2026-11-30 as its own step (Section 13.13).
- Turning Slack off: deploy the framework with EnableSlack=false first, then the foundation. While the framework imports finops-foundation-SlackWebhookSecretArn, CloudFormation will not let the foundation remove the export, and deploy.sh deploys the foundation first.
- cfn-lint reports W1030 for the empty SlackWebhookUrl default (the same false positive as ExistingMonitorArn): the secret is only created when the rule has guaranteed a value. `sam validate --lint` on template.yaml passes.
- finops-slack-notifier receives the shared Globals environment (PROFILE, SCAN_REGIONS, STATE_TABLE_NAME, LOG_LEVEL) like every function and uses only SLACK_SECRET_ARN and LOG_LEVEL.

### 13.13 finops-common 1.4.0: SNS subject limit (open issue 23, built and deployed 2026-11-30)

SNS Publish requires a subject "less than 100 characters long" and doesn't say whether it counts characters or bytes. The anomaly processor (Section 13.11) already kept its subject to 99 UTF-8 bytes with its own shorten(). The remediator cut its three subjects with [:100], which is one over the limit and counts characters, so a subject with multi-byte characters could still pass 100 bytes. No live subject came near the limit. The longest possible one is an approval or failure subject for an RDS instance with a 63-character identifier, the RDS maximum.

As built: a new module, finops_common/text.py (layer 1.4.0), holds SUBJECT_MAX_BYTES = 99, ELLIPSIS, utf8_len(), shorten() (moved unchanged from the anomaly processor) and sns_subject(text), which is shorten(text, 99). shorten() cuts whole characters only and drops a trailing space, dash or comma before the "…". The remediator's digest, approval-request and failure-alert subjects now go through sns_subject(). The anomaly processor imports shorten(), utf8_len() and SUBJECT_MAX_BYTES from the layer and builds the same subjects as before. The full resource ID always stays in the message body. template.yaml is unchanged: SAM publishes a new layer version whenever the folder changes.

| Subject | Longest case | As sent |
| --- | --- | --- |
| Digest | "[finops] N new findings - APPROVAL (PRODUCTION)" | About 50 bytes, never cut |
| Approval needed | snapshot-and-delete for a 63-character RDS name: 109 bytes | 99 bytes: the first 50 characters of the name, then "…" |
| Action failed | The same case: 107 bytes | 99 bytes: the first 52 characters of the name, then "…" |
| Cost anomaly | As in Section 13.11 | At most 99 bytes, the service name shortened, the region kept |

Tests: tests/test_common_text.py has 12 cases: the layer version, the six shorten() cases moved from tests/test_anomaly_processor.py, no split inside a 2-byte character, 99 bytes kept as is, 100 characters cut to 99 bytes, and a 60-character subject of 120 bytes cut by bytes. tests/test_remediator_actions.py gains test_long_rds_name_subjects_are_cut_to_99_bytes, which checks the approval and failure subjects for a 63-character RDS name (99 bytes each, full name in the body). It fails on the old [:100] code. The suite has 479 tests (472 - 6 moved + 12 + 1), all passing (2026-11-30).

Deploy (2026-11-30 15:27 MYT, DEPLOY_CONFIRM=true): the layer is now finops-common:6. The change set was + CommonLayere374240cee, - CommonLayer36e230bb54, * the nine functions, dynamic * on the six schedules and SchedulerRole, and dynamic * with Replacement Conditional on the two Lambda SNS subscriptions (AnomalyProcessorFunctionAnomalyRaw, SlackNotifierFunctionAlerts). Those two rows appear whenever their function is modified. SAM sets each subscription's Endpoint to !GetAtt <Function>.Arn, and a changed Endpoint would replace the subscription. The function ARN does not change in an update, so nothing was replaced: both subscription ARNs were the same before and after, and CloudFormation logged events only for the layer and the nine functions.

Live check: test volume vol-030a0eae4609aaf39 (finops-test=true) was detected at 08:09:30Z. Scheduled run c26b0d30-847 (08:15:04Z, layer :6) sent "[finops] 1 new finding - ACTIVE (LAB)", and the text was identical in email and Slack. The volume was deleted before its 1-hour TEST grace ended, so no approval request was sent. Evidence: docs/evidence/subject-limit-i23-20261130.md.

---

## 14. Phase 4: reporting, dashboard and packaging (design approved 2026-11-30)

Phase 4 makes the savings visible through a weekly report and a dashboard, and proves R10: the framework stack can be deleted and redeployed with one command, a second region can be deployed and removed cleanly, and the foundation keeps every record throughout. Already in place from Phase 3: the reports bucket with the plan's settings (Step 3.2), all 14 framework parameters, and the foundation's Slack parameters and rule. Decisions below marked "(choice)" are not set by the plan.

### 14.1 Build order

| Step | Content | M4 exit bullet |
| --- | --- | --- |
| 4.2 | Foundation: CreateDashboard, Origin Access Control, distribution finops-dashboard, reports bucket policy, exports | Dashboard through CloudFront, bucket private |
| 4.3 | finops-reporter: code, tests, function, log group, schedule, alarm, role changes, IAM matrix | Weekly summary matches data.json |
| 4.4 | Dashboard page and Chart.js, uploaded by deploy.sh | Dashboard loads; a new data.json shows on the next load |
| 4.5 | scenarios/template.yaml, scenarios/estate.py, teardown-scenarios.sh | Scenario template in both regions, removed by teardown-scenarios.sh |
| 4.6 | deploy.sh region and test-deployment overrides (open issue 6), teardown-test-region.sh, us-east-1 clean deploy and teardown | us-east-1 bullets |
| 4.7 | sam delete finops-framework, then ./deploy.sh | Delete and redeploy keeps history, audit records and subscriptions |
| 4.8 | Amazon Quick trial: screenshots, then cancel | Quick cancelled (D12: trial account deleted unused 2026-12-06, trial forfeited) |

Decision 5 (2026-11-30): Step 4.8 runs after the first Phase 5 scenario sessions, when findings/ holds real records, which is what the plan's "once findings/ holds real records" asks. M4 is signed off with only that bullet open, and the bullet closes when the cancellation is confirmed. Open issue 20 (Profile STANDARD, RdsEscalateAfterStops 3) waits until after Phase 5, which needs TEST. Step 4.7 redeploys with the samconfig values in force at the time.

### 14.2 Dashboard hosting (foundation, Step 4.2)

| Item | Setting |
| --- | --- |
| Parameter | CreateDashboard, "true" or "false", default "true". Condition CreateDash. The us-east-1 test sets "false" |
| Origin Access Control | AWS::CloudFront::OriginAccessControl, name finops-dashboard-${AWS::Region} (names are unique per account), origin type s3, signing always, sigv4. If CreateDash |
| Distribution | AWS::CloudFront::Distribution, comment finops-dashboard. One origin: the reports bucket's regional domain name with the OAC and OriginPath /dashboard, so a viewer path /index.html reads dashboard/index.html and nothing outside dashboard/ can be addressed. DefaultRootObject index.html. Default behaviour: CachingOptimized managed policy (658327ea-f89d-4fab-a63d-7e88639e58f6). Second behaviour, path /data.json (the object dashboard/data.json): CachingDisabled managed policy (4135ea2d-6df8-44a3-9df3-4b5a84be39ad), as the plan says. Both: GET and HEAD only, redirect-to-https, compress on. Default CloudFront certificate, HTTP/2 and 3, IPv6 on. PriceClass_200 (choice): viewers in Malaysia are served from Asian edge locations. If CreateDash |
| Bucket policy | New ReportsBucketPolicy, if CreateDash: allow cloudfront.amazonaws.com s3:GetObject on arn:aws:s3:::finops-reports-<account>-<region>/dashboard/* only, with StringEquals AWS:SourceArn on this distribution's ARN (choice: the plan names the bucket as the origin; limiting the grant to dashboard/* keeps findings/, anomalies/ and costs/ unreadable even through CloudFront). A service principal with a SourceArn condition is not public, so Block Public Access stays fully on |
| Missing objects | No s3:ListBucket for CloudFront, so a missing key returns 403, not 404. The page handles a missing data.json (Section 14.4) |
| Exports | DashboardDistributionId (if CreateDash) and DashboardUrl, always exported: https://<domain>/ or the word none when CreateDash is false. An export cannot be empty, and an always-present export lets the reporter import it in every region |
| Cost | CloudFront's always-free allowance (1 TB out, 10 million requests a month) covers the dashboard |

Built and deployed 2026-11-30 (Step 4.2, foundation UPDATE_COMPLETE 09:17:27Z, change set exactly + DashboardDistribution, + DashboardOriginAccessControl, + ReportsBucketPolicy; framework unchanged). Distribution ECH3DY6NVVNP7, https://dt1x3vdyam2wu.cloudfront.net/, Deployed, PriceClass_200, OriginPath /dashboard, behaviour data.json. get-bucket-policy-status IsPublic false; 13 exports. Access test with a temporary dashboard/ping.txt: read through CloudFront; http gave 301; the root 403 (no index.html yet); /findings/ 403; the object's direct S3 URL 403. ping.txt deleted afterwards.

### 14.3 finops-reporter (framework, Step 4.3)

| Item | Setting |
| --- | --- |
| Function | finops-reporter, python3.12, arm64, layer finops-common, ReporterRole, 256 MB, 120 s (choice) |
| Log group | /aws/lambda/finops-reporter, 30 days, created by the stack. The role's log permission becomes !GetAtt ReporterLogGroup.Arn, which removes the last !Sub-built ARN and closes D4 |
| Schedule | finops-report, cron(0 2 ? * MON *), Asia/Kuala_Lumpur, in both profiles (decision 4: a weekly summary is not sent hourly under TEST; checks invoke the function by hand). Input {"source": "schedule"}. SchedulerRole may also invoke finops-reporter |
| Retries | EventInvokeConfig MaximumRetryAttempts 0 (choice): a retry could send a second summary email. A failure shows through the alarm instead |
| Alarm | finops-reporter-errors, the same shape as the other four, to finops-alerts (choice). 9 of the 10 free alarm metrics |
| Environment | REPORTS_BUCKET and ALERTS_TOPIC_ARN (imports), DASHBOARD_URL (import of DashboardUrl), plus Globals (STATE_TABLE_NAME, PROFILE and others) |

One run, in order. Any failure raises, so a half-built report is never written and the alarm fires:

1. **Costs.** One Cost Explorer GetCostAndUsage call (client in us-east-1): the 90 days before today (UTC, end exclusive), granularity DAILY, metric UnblendedCost, grouped by SERVICE, filtered to RECORD_TYPE Usage so the account's credits do not cancel the spend line. Further pages are followed if NextPageToken comes back (each page is one $0.01 request). The raw responses are saved to costs/year=/month=/day=/ce-<UTC time>-<run id>.json.
2. **State table.** Query status-index once per status and sum, from the static price table's figures already on each record:
   - open waste (DETECTED, IN_PROGRESS, PENDING_APPROVAL, REJECTED, SNAPSHOT_PENDING, FAILED): count and estimated monthly cost by waste type, untagged findings using untagged_daily_cost_usd as the remediator does;
   - removed waste (REMEDIATED): est_monthly_saving_usd by waste type, and a cumulative line by remediated_at date. Untagged findings save 0, as Section 10 says;
   - EXCLUDED: reported as history, count and cost, never as waste still to remove, because the record stays EXCLUDED after its resource is deleted (open issue 11);
   - RESOLVED: count only.
   A REMEDIATED untagged record is never re-raised if the tag is removed later (open issue 19). The report notes this as a limitation and does not try to correct for it.
3. **Anomalies** (decision 3). List anomalies/ and read each record. Group by anomaly_id and keep the latest record of each, because AWS repeats alerts while an anomaly continues (open issue 22). Leave out subscription_name finops-m3-sample (the D9 sample) and count anomaly-unparsed records separately. History shown: anomaly start date, service, region, largest impact. Reading every key is fine at this scale. Past 1,000 keys the reporter reads only the newest 1,000 and says so in data.json.
4. **Recovery rate** (decision 1, Section 14.5).
5. **dashboard/data.json**, Content-Type application/json, Cache-Control no-store. Written before the email, so the email never reports figures the dashboard lacks.
6. **Weekly summary email** to finops-alerts (so Slack gets it too), subject "[finops] Weekly summary - <YYYY-MM-DD>" through sns_subject(). Every figure in it is taken from the same object that was written to data.json, which is what makes the M4 check "figures matching data.json" exact. Body: spend over the last 7 and 30 days, open waste, removed waste and cumulative saving, recovery rate with its estate, anomalies, the record counts, mode and profiles, and the dashboard URL.

data.json carries schema_version 1, generated_at, run_id, mode, safety_profile, profile, price_table_date, and one block per chart: spend (dates and the top 8 services plus "Other"), waste_by_category, savings (cumulative series and total), recovery, anomalies and counts by status.

ReporterRole changes (decision 3 and Section 14.5):

| Change | Statement |
| --- | --- |
| Add | s3:ListBucket on the reports bucket with s3:prefix limited to anomalies/ and costs/estate/ |
| Add | s3:GetObject on anomalies/* and costs/estate/* |
| Unchanged | ce:GetCostAndUsage, dynamodb:Query on the state table and status-index, s3:PutObject on costs/* and dashboard/*, sns:Publish on finops-alerts, the own log group |

SchedulerRole gains lambda:InvokeFunction on finops-reporter. scripts/iam_matrix.py gains the new allowed cases plus denied ones: GetObject on findings/ and remediation-audit/, ListBucket on findings/, any ec2 or rds write, invoking anything other than the reporter from SchedulerRole's new statement. The matrix re-runs under LAB after Step 4.3.

Built and deployed 2026-11-30 (Step 4.3, 19:05 MYT): change set + ReporterFunction, ReporterFunctionEventInvokeConfig, ReporterLogGroup, ReportSchedule, ReporterErrorsAlarm; * ReporterRole, SchedulerRole, RemediatorFunction (open issue 18 wording); dynamic * on the six existing schedules. D4 closed: the reporter log group is now !GetAtt. IAM matrix 334 of 334 under LAB. Tests 507. First live run 11:25:19Z (run 5d0b55d4-9fe): costs/ file written; data.json served by CloudFront with no-store and a cache miss on every request; email and Slack summary identical, every figure equal to data.json; record counts equal to a table scan. Cost Explorer returns all 90 days, zero where nothing was billed. Evidence: docs/evidence/reporter-first-run-20261130.md.

### 14.4 Dashboard page (Step 4.4)

Decision 2: the page lives in the repository's dashboard/ folder as index.html, app.js and a pinned copy of Chart.js 4 (chart.umd.min.js, MIT licence, version and checksum recorded in this section at Step 4.4). deploy.sh uploads these three files to dashboard/ in the reports bucket after the foundation deploy, only when CreateDashboard is true, with explicit content types. It never writes data.json and never deletes. R10 stays one command, and the page makes no request outside its own origin.

The page fetches data.json with cache: "no-store" and draws the plan's five charts: spend trend, waste by category, cumulative savings, recovery rate and anomaly history. Above them it shows generated_at and the mode and profiles. A Content-Security-Policy meta tag limits scripts and data to 'self', which is why the page script is a separate app.js rather than inline. If data.json is missing (403 from CloudFront) the page says the reporter has not run yet.

As built (Step 4.4, 2026-11-30): Chart.js 4.6.2 (npm chart.js 4.6.2, dist/chart.umd.min.js, MIT licence banner kept in the file, 212,619 bytes, SHA-256 3f288f4f26882c26b58931fb586a9b4f30370b5de38d69dc005b0bd05b08e113). Content-Security-Policy: default-src 'none'; script-src 'self'; connect-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; base-uri 'none'; form-action 'none' (choice: the page's CSS is one inline style block, so styles allow 'unsafe-inline'; scripts and data stay 'self' only). Layout: four stat tiles (spend last 30 days, waste still open, estimated saving, recovery rate), then the charts: daily spend (line, one series), spend by service (ranked horizontal bars, one hue, top 8 plus Other), waste by category (grouped horizontal bars: open, removed, excluded), cumulative estimated saving (stepped line), recovery rate (figure plus two meters: removed, and detected but not removed; "n/a" with its reason when there is no estate), cost anomalies (columns of impact by start date, or "No cost anomalies recorded"). Every chart has a table view in a details element, so no value depends on a tooltip or on colour. Colours: categorical slots 1-3 of the dataviz reference palette (light #257de0, #f47230, #00b894; dark #338ced, #e76624, #00a888), light and dark mode from prefers-color-scheme; validator: all checks pass in both modes, the light-mode contrast warning for slots 2-3 is met by the table views. Rendered with headless Chrome against the first live data.json, a synthetic file with a recovery rate and anomalies, and no data.json; no script errors in any. deploy.sh copies the three files with Content-Type set and Cache-Control max-age=300 (index.html, app.js) or 86400 (chart.umd.min.js), after both stacks deploy, only when the foundation has a DashboardDistributionId output.

Deployed 2026-11-30 19:4x MYT (both stacks no changes; deploy.sh uploaded the three files). Through CloudFront: page, app.js and Chart.js 200 with the set content types, page Cache-Control max-age=300, the served Chart.js SHA-256 equal to the repository's. Browser check, then a manual reporter run (3672e5da-630) and a normal reload showed the new run in the header: M4's dashboard bullet met. Evidence: docs/evidence/dashboard-page-20261130.md.

### 14.5 Recovery rate on the dashboard (decision 1)

R13 puts the Phase 5 recovery rate on the dashboard and in the weekly summary: monthly cost of waste removed by completed actions ÷ monthly cost of the whole scenario estate before the framework ran. The state table cannot give the denominator, because healthy resources (S1n, S2n, the other root volumes) never get a record. So the estate is written down when it is created:

- scenarios/estate.py (Step 4.5) reads the scenario stacks' resources in both regions after a deploy, prices each one from the static price table in finops-common (the same table the scanners and the remediator use, so both terms match, as the plan requires), and writes costs/estate/estate-<UTC time>.json: the session start time, every resource with its type, region, scenario ID and monthly cost, and the total. It runs with the operator's credentials, not the reporter's.
- The reporter reads the newest file under costs/estate/ (keys sort by time). Recovery rate = the sum of est_monthly_saving_usd over REMEDIATED records whose remediated_at is at or after the estate's start time, ÷ the estate's monthly total, × 100. Beside it, as the plan asks, the rate of waste detected but not removed (alert-only, open and EXCLUDED findings of the same session, as a share of the same estate).
- With no estate file the dashboard and email show the rate as "n/a (no scenario estate recorded)" rather than a number with a guessed denominator.

The report states that a scenario estate built mostly from waste gives a far higher rate than a real account would.

### 14.6 Scenarios and packaging (Steps 4.5 to 4.7)

Fixed by the plan: scenarios/template.yaml with ScenarioSet (ALL in ap-southeast-1, S6_ONLY in us-east-1), finops-test=true on everything, CostCenter=finops-scenarios except on the S5 targets, standard CPU credits, root volumes declared in BlockDeviceMappings, PropagateTagsToVolumeOnCreation true, CopyTagsToSnapshot true on the database. teardown-scenarios.sh deletes both scenario stacks, then every snapshot tagged finops-test=true in both regions. Its detailed design (which scenarios are optional by parameter because of cost, such as S8d and S9, and how the database password is handled) is settled at Step 4.5.

Step 4.5 design (decisions 2026-12-01, all as recommended):

| Item | As designed |
| --- | --- |
| Sets and switches | ScenarioSet keeps the plan's two values. ALL always creates the core set: S1 (and S1r), S1n with S2n attached, S2, S3, S7, and a shared security group with no inbound rules, about USD 40 a month. Four switches, all default false, add the rest (choice: a forgotten switch costs less, never more): IncludeRds (S4, used by S4e and S5), IncludeDnsZone (S3n: Elastic IP, private hosted zone finops-scenarios.internal and the A record s3n.finops-scenarios.internal), IncludeNvme (S8d, c5d.large; switched off by a stack update once its approval request has arrived, to stay near the plan's "under 1 hour"), IncludeLoad (S9, m5.large, about USD 2.90 a day, in its own session because its USD 87.60 a month would dominate a session's estate and recovery rate). S6_ONLY creates only the S6 volume in the region's first zone. Not a deviation: every Phase 5 scenario is in the one template, and ScenarioSet keeps its two plan values |
| Instances | Amazon Linux 2023 x86_64 from the public SSM parameter; t3.micro for S1, S1n and S7; c5d.large for S8d; m5.large for S9 (not burstable, so its steady load never throttles; plan estimate USD 3 a day). Standard CPU credits on every T instance. One network interface with AssociatePublicIpAddress false (default subnets would otherwise add a billed public IPv4). Root volume declared in BlockDeviceMappings (/dev/xvda, 8 GiB gp3), PropagateTagsToVolumeOnCreation true, IMDSv2 required, no key pair. S1n and S9 run scenarios/busy-load.sh as user data (about 9% CPU, above CpuThreshold) |
| Volumes and addresses | S2, S2n, S6: 1 GiB gp3. S2 and S2n in the zone of S1 and S1n. S3 and S3n: Elastic IPs in the VPC domain |
| Database (S4) | postgres, db.t4g.micro, 20 GiB gp3, single-AZ, not publicly accessible, no automated backups, CopyTagsToSnapshot true, the scenario security group. ManageMasterUserPassword true: RDS keeps the password in its own Secrets Manager secret and deletes it with the instance, so no password is typed, stored or committed (the framework never logs in; the scanner reads CloudWatch metrics). DeletionPolicy and UpdateReplacePolicy Delete, because CloudFormation's default for RDS is Snapshot and would leave a snapshot at every teardown. No DBInstanceIdentifier: CloudFormation names it, so each session's database has a new ARN and never inherits an earlier session's state record (a REMEDIATED record with the same ARN would be read as a restart and count a stop cycle) |
| Tags | On each resource, not on the stack: finops-test=true, finops-scenario=<ID>, Project=finops-scenarios (choice: not finops-framework, because Phase 5 measures the framework's own cost with Project=finops-framework), Name finops-scenario-<ID>, CostCenter=finops-scenarios except on S1 (and so S1r) and S4, the S5 targets. S7 also finops-exclude=true |
| Network parameters | SubnetId and VpcId, empty by default and required by the AllNeedsNetwork rule for ScenarioSet=ALL. cfn-lint W1030 (the empty default against the ID pattern, as in open issue 6) is switched off in this template's metadata |
| scenarios/deploy-scenarios.sh | Choice, not in the plan's script list. Looks up the default VPC and its subnet in SCENARIO_AZ (default ap-southeast-1a), deploys finops-scenarios with ScenarioSet=ALL in ap-southeast-1 and S6_ONLY in us-east-1 (aws cloudformation deploy), prints both stacks' outputs, then runs estate.py. Options --rds, --dns, --nvme, --load and --no-estate (for a mid-session update that only switches something off, so the session's estate and recovery rate are not restarted) |
| scenarios/estate.py | Reads each region's finops-scenarios stack resources and prices them from finops_common.prices: instance hours, every EBS volume including root volumes (labelled S1r, "<ID> root"), Elastic IPs, RDS instance hours and storage. The hosted zone, record, security group and attachment are listed under not_priced with the reason. A resource the table cannot price stops the script and nothing is written. Writes costs/estate/estate-<UTC time>.json (created_at in the reporter's ISO format, price_table_date, regions, resources, not_priced, total_monthly_usd) with the operator's credentials; --dry-run prints only |
| teardown-scenarios.sh | Deletes both finops-scenarios stacks and waits; a resource the framework already removed counts as deleted. Lists every EBS snapshot and manual RDS snapshot tagged finops-test=true in both regions, asks y/N (TEARDOWN_CONFIRM=false skips the prompt), deletes them (an RDS snapshot still being created is reported and left for the next run), then prints a final check of stacks and snapshots per region. Touches nothing else |
| Tests | tests/test_scenarios.py, 18 cases: switch defaults and resource sets, tags and the S5 targets, no public IP, standard credits, gp3 root and IMDSv2 on every instance, the user data equal to scenarios/busy-load.sh, database settings, the S3n record, volume sizes, the network rule; estate pricing of each resource type against the static table, root-volume labels, unpriceable and unknown resources stopping the script, the estate file read back by the reporter's newest_estate and recovery, a region without the stack skipped, dry run, no stacks, and a missing stack. 525 tests in all |
| M4 check | Deploy ALL with all four switches plus S6_ONLY straight after a :15 remediator run, check tags, public IPs, credits and database settings, run estate.py and the reporter once, then tear everything down before the next :00 scan, so the live ACTIVE framework does not act on these resources (that is Phase 5's job). About USD 0.40 |

M4 check done 2026-12-01 (Step 4.5b): deployed with all four switches after the 16:15 MYT run; every check above held (no public IP on five instances, standard credits, tags and the S5 gaps, gp3 roots, database settings, the S3n record, S6 in us-east-1a); estate USD 230.69 a month (estate-20261201T082348Z.json), equal to the hand calculation; the reporter read it (recovery 0.0%); teardown-scenarios.sh removed both stacks before the 17:00 scan, no snapshots, nothing left. Evidence: docs/evidence/scenario-template-m4-20261201.md.

deploy.sh gains a region override and a test-deployment switch that applies the plan's us-east-1 settings: CreateAccountWide=false, CreateConfigRecorder=false, CreateDashboard=false, ProtectAuditRecords=false, EnableSlack=false in both stacks, Mode=DRY_RUN, ScanRegions=us-east-1. teardown-test-region.sh deletes the framework stack, then the foundation stack, then what Retain kept (both buckets with every object version, the state table, the signing-key secret with --force-delete-without-recovery), and refuses to run against ap-southeast-1. Step 4.7 runs sam delete on finops-framework and then ./deploy.sh in ap-southeast-1.

Step 4.6 design (decisions 2026-12-01, all as recommended):

| Item | As designed |
| --- | --- |
| Settings | Two new samconfig.toml sections, [test-foundation] and [test-framework], region us-east-1, same stack names (stacks are regional). Foundation: same AlertEmail and ApproverEmail, CreateAccountWide, CreateAnomalyMonitor, CreateConfigRecorder, CreateDashboard, ProtectAuditRecords and EnableSlack all false. Framework: Mode DRY_RUN, ScanRegions us-east-1, EnableSlack false, Profile TEST (choice: hour-scale windows so a manual run produces a digest within the session; the plan fixes only Mode and ScanRegions), SafetyProfile LAB, other parameters at the template defaults. The home sections are untouched and never read in test mode |
| deploy.sh | `./deploy.sh --test-region` sets the region to us-east-1 and the sections to test-foundation and test-framework; refuses SLACK_WEBHOOK_URL; everything else (validation, change sets, the subscription check, the dashboard step that skips without a distribution) runs as for the home region. Still no delete call |
| Artifacts | No SAM-managed bucket in us-east-1 (it would outlive the test). The foundation uploads nothing and is under 51,200 bytes, so SAM needs no bucket for it (checked in SAM CLI 1.174.1 source: a bucket is required only above that size or when something is uploaded). The framework's code goes to the test region's own reports bucket, finops-reports-<account>-us-east-1, under sam-artifacts/, which teardown empties |
| Something to find | The scenario stack with ScenarioSet=S6_ONLY alone in us-east-1. The test EBS scanner detects S6, and the DRY_RUN digest arrives from the us-east-1 finops-alerts topic: alerting works end to end, and a fresh DRY_RUN deployment emails but takes no action (R1). Run between a :15 remediator run and the next :00 scan, so the home framework (ACTIVE, every region) does not record S6 as well |
| Email | The two new topics' email subscriptions (same two addresses) are confirmed once with aws sns confirm-subscription --authenticate-on-unsubscribe true and the token from each email: the one manual step R10 allows |
| teardown-test-region.sh | Refuses ap-southeast-1, a malformed region name, and any region whose finops-foundation was deployed with CreateAccountWide other than false (all before any delete call; checked with a stub aws). Uses the templates' fixed names, so a re-run works after the stacks are gone. Shows what it will delete and asks for the region name to be typed (choice: stricter than y/N, since none of it can be undone; TEARDOWN_CONFIRM=false skips it). Order: finops-framework, finops-foundation, both buckets (every object version and delete marker, 1,000 at a time), finops-resource-state, finops/approval-signing-key and finops/slack-webhook if present with --force-delete-without-recovery. Then a sweep of the region counting stacks, functions, layers, tables, buckets, secrets, topics, log groups, alarms and schedules named finops (a failed listing counts as not clean); any count above 0 fails the script. The scenario stack is left for teardown-scenarios.sh, as the plan's bullet allows |
| Checks | No account-wide duplicates: still one CloudTrail trail, one budget, one anomaly subscription, one CloudFront distribution, and no Config recorder in us-east-1. Nothing recorded outside us-east-1: the scanners report only us-east-1 as scanned, and every item in the test state table has region us-east-1. After teardown: the sweep shows 0 |
| Tests | tests/test_test_region.py, 6 cases: both test sections (region, stack names, no resolve_s3, tags as at home), the foundation's values, the framework's DRY_RUN and us-east-1 scanning and artifact bucket, the home sections unchanged, deploy.sh switching only with the flag and never deleting, teardown-test-region.sh's refusals, names and order |

Open issue 27 (found 2026-12-01 in Step 4.6a): scenarios/estate.py imported finops_common straight from layers/common without turning bytecode off, so its run at 08:23:48Z (Step 4.5b) left layers/common/python/finops_common/__pycache__ (two cpython-312 .pyc files). SAM zips that folder as it is, so the regression run of ./deploy.sh at 16:57 MYT, expected to change nothing, published finops-common:7 (the :6 source plus the two .pyc files) and updated every function on it. Same Python source, so no change in behaviour, and no subscription was replaced (no events for them). Fix: estate.py sets sys.dont_write_bytecode before the import, as tests/conftest.py already does; deploy.sh stops before deploying if any __pycache__ or .pyc is under layers/common and prints the removal command (it still deletes nothing); two tests pin both. Cache folder removed by hand, then DEPLOY_CONFIRM=true ./deploy.sh at 17:22 MYT: the change set added CommonLayere374240cee, the same content-hash logical ID as :6, so finops-common:8 is byte-for-byte the :6 source; the layer zip lists exactly the 11 .py files and no __pycache__; all ten functions on :8; :7 deleted. Evidence: docs/evidence/layer-cache-i27-20261201.md.

Step 4.6b done 2026-12-01 18:16-19:04 MYT: foundation exactly the 11 expected Adds with no deployment bucket; framework all Adds without the Slack notifier, code in the test reports bucket under sam-artifacts/; both subscriptions confirmed with ConfirmationWasAuthenticated true; the five scanners reported only us-east-1 and the EBS scanner found S6; the DRY_RUN remediator alerted 1 and acted on nothing, and its digest arrived from the us-east-1 topic; the test state table held one item, region us-east-1; account-wide counts identical before and after. teardown-test-region.sh needed two Git Bash fixes found on its first runs: the delete batch is now a relative file in the repository folder (the Windows AWS CLI cannot open Git Bash's /tmp inside file://), and the script exports MSYS_NO_PATHCONV=1 (Git Bash had rewritten the /aws/lambda/finops- prefix into a Windows path, so the log-group listing failed and the sweep showed "?"). Final run: everything not present, every sweep line 0. M4 bullets 3 and 4 met. Evidence: docs/evidence/us-east-1-clean-deploy-20261201.md.

Step 4.7 (2026-12-01, 21:20-23:48 MYT). The plan fixes the test (sam delete of finops-framework, then ./deploy.sh, with no console step) and the result (finding history, audit records and email subscriptions survive; approvals outstanding before the delete return to DETECTED on the first scheduled run because their tokens are gone). Where each resource lives decides what survives. The state table, both buckets, the three topics with their email subscriptions, the signing key and the Slack secret are foundation resources, so a framework delete cannot touch them. Everything in the framework stack comes back new: the ten functions and their log groups (log history is lost), the layer (new version number, same content-hash logical ID), the eleven roles (new name suffixes), finops-approvals (empty), the approval handler's function URL (new hostname), the two Lambda SNS subscriptions, the seven schedules and the five alarms. Approvals need nothing extra: a PENDING_APPROVAL record whose token is not in finops-approvals is the sweep's token_missing case (Section 13.6, proven by hand in M3), and the record is then due again, so the same run sends a new request on the new URL.

As run. The first `sam delete` (CloudTrail DeleteStack 21:20:35 MYT) came before the planned "before" snapshot and before any approval was outstanding, so the step became two cycles. Cycle 1: snapshot after the delete (nothing of the framework left, foundation unchanged), `DEPLOY_CONFIRM=true ./deploy.sh` (foundation no changes; framework 61 Adds, no Modify or Delete), snapshot after the redeploy, IAM matrix 334/334 on the new roles, then the first scheduled scans (22:00) and remediator run (22:15) with the digest by email and Slack. State-table counts, email subscription ARNs (ConfirmationWasAuthenticated true), secrets and object counts under remediation-audit/, findings/, anomalies/, costs/ and dashboard/ were the same before and after. Cycle 2: a 1 GiB test volume reached PENDING_APPROVAL through a manual remediator run at 22:55:19 (expiry 23:55:19 under D8), then DeleteStack at 23:03:45 and a redeploy finished before 23:10, leaving the record PENDING_APPROVAL with a valid expiry and finops-approvals empty. The first scheduled run, 23:15:49, reported token_missing 1, wrote a sweep-reset audit record (PENDING_APPROVAL -> DETECTED) and sent a new request on the new URL in the same run; the old link returned an error page; approving the new link snapshotted the volume, a later run deleted it (REMEDIATED), and teardown-scenarios.sh removed the snapshot. The approval had to be requested by hand between two :15 runs because the sweep checks expiry before the token: with a 1-hour TEST link, a request made by a scheduled run expires at the next one and would be swept as approval_expired instead. M4 bullets 1 and 2 met. Evidence: docs/evidence/framework-redeploy-m4-20261201.md and the four state snapshots of 2026-12-01 (after-delete, after-redeploy, before-delete-2, after-redeploy-2).

What a redeploy costs, for the report and open issue 28: approval links sent before it stop working (handled by the sweep, as shown); function logs from before it are deleted (audit records and CloudTrail are kept); role names, subscription ARNs and the layer version number change, so STATE is refreshed from scripts/state_snapshot.ps1 afterwards; while the framework is absent, finops-anomaly-raw has no subscriber and SNS drops any anomaly alert published then (about 10 and 5 minutes here); and a scheduled run that falls inside the gap is skipped, not run later (none did). scripts/state_snapshot.ps1 gained the subscription ARNs, each email subscription's ConfirmationWasAuthenticated, and object counts per prefix for this step.

Phase 4 carries in: open issues 6, 11, 18 (digest wording, tidied in Step 4.3), 19, 20, 21 and 22, and D4's last item (closed by Section 14.3).

## 15. Phase 5: evaluation (design approved 2026-12-02)

Phase 5 runs the plan's scenario set and scores the framework against a ground truth written down before the first session (M5 bullet 1). This section fixes everything the plan leaves open before any session runs: the session plan, the ground truth and how it is scored, the definition of each measured result, the Compute Optimizer agreement test and the evaluation survey. Fixing the scoring rules now means no result can be scored by a rule chosen after it was seen. All seven decisions were approved as recommended on 2026-12-02. None changes the plan, so there is no new deviation. Phase 5 starts on 2026-12-02. The final submission is 16 Dec 2026 (D11), so Phase 5 runs from 3 to 14 Dec, with 15 Dec kept spare.

### 15.1 Build order

| Step | When (MYT) | Content | M5 exit bullet |
| --- | --- | --- | --- |
| 5.1 | 2 Dec | This design | |
| 5.2 | 2 Dec | scenarios/ground-truth.csv, scripts/evaluate.py, tests/test_evaluate.py, this section. Committed before Session 1's first CreateStack | 1 |
| 5.3 | 3 to 5 Dec | Session 1: DRY_RUN, the Compute Optimizer long run and S9 (scenario stack created 10:17:48 MYT on 3 Dec, after the 10:15 run; capped at 56 h; ended 5 Dec) | 2, 3 |
| 5.4 | 5 Dec (a day early) | Session 2: APPROVAL, demo video recorded (scenario stack created 12:17:41 MYT, after the 12:15 run) | 3 |
| 5.5 | 6 Dec | Session 3: ACTIVE | 3 |
| 5.6 | 7 Dec | Scoring: results tables, snapshot IDs, screenshots; teardown check and the account back to framework-only spend | 4, 5 |
| 5.7 | 6 Dec | Step 4.8 Amazon Quick (closes M4 bullet 8). The trial account was deleted unused the same day in the belief it had no trial; trial forfeited (D12) | |
| 5.8 | 6 Dec, after Session 3 | Final deployment, open issue 20 (Profile STANDARD, RdsEscalateAfterStops 3, Mode decided then) | |
| 5.9 | 6 to 8 Dec | Evaluation survey: questionnaire and pilot ready by 6 Dec, sent 6 or 7 Dec, closed 8 Dec; analysis by 9 Dec | |
| 5.10 | 14 Dec | Framework running cost (STANDARD, 7 to 12 Dec) and the cost-benefit figure (Section 15.10). Read on 14 Dec, because Cost Explorer still had 12 Dec incomplete on the 13th; computed by scripts/running_cost.py into docs/evidence/phase5/costs/running-cost.md | |
| 5.11 | 9 to 14 Dec | M5 sign-off and final report; 15 Dec spare; submission 16 Dec | 6 |

The M5 bullet 1 evidence is the commit time of scenarios/ground-truth.csv against the CloudTrail CreateStack time of Session 1's finops-scenarios stack. results.md also prints the file's SHA-256, so the scored file can be matched to the committed one.

### 15.2 Sessions (decision 1)

Each session deploys finops-scenarios in ap-southeast-1 (ScenarioSet=ALL) and us-east-1 (S6_ONLY) under Profile=TEST, as the plan says, and follows the same order: deploy straight after a :15 remediator run so every resource exists at the next :00 scan (this is also what lets S5 tag all three targets in one run); run evaluate.py capture; run the reporter by hand and screenshot the dashboard; run teardown-scenarios.sh. The Mode change before each session is a samconfig.toml [framework] edit and `DEPLOY_CONFIRM=true ./deploy.sh`.

| | Session 1 (DRY_RUN) | Session 2 (APPROVAL) | Session 3 (ACTIVE) |
| --- | --- | --- | --- |
| Deploy | `./scenarios/deploy-scenarios.sh --rds --dns --nvme --load` | `--rds --dns --nvme` | `--rds --dns --nvme` |
| During the session | After the second digest (about 2 h, once EC2 and RDS have been judged): `--load --no-estate` removes S4, the S3n zone (well inside its 12 hours) and S8d. After 24 h: `--no-estate` removes S9 | S8d switched off with `aws ec2 terminate-instances` once its approval request arrives (change of 2026-12-05, below). After the framework stops S4: `aws rds start-db-instance` by hand (S4e) | as Session 2 |
| Approvals given | none (DRY_RUN never claims) | S1, S2, S3, S4, S4e, S6 | S2, S3, S4e, S6 (S1 and S4 stop automatically) |
| Ends | When Compute Optimizer has a rightsizing finding for both S1 and S1n, at most 56 h | When S4e's final snapshot exists and S2 and S6 are deleted | as Session 2 |
| Length and cost | up to 56 h, about USD 6 | about 5 to 6 h, about USD 1 | about 5 to 6 h, about USD 1 |

S9 runs in Session 1 instead of its own session (a change to Section 14.6's plan for it). Section 14.6 kept S9 apart because its USD 87.60 a month would swamp a session's recovery rate. In DRY_RUN the rate is 0% by definition, so that reason does not apply, and a separate day is saved. DRY_RUN also means nothing can stop S9 if it were wrongly flagged. The cost is a diluted "detected but not removed" share for Session 1, which the report states. Cost Anomaly Detection works from Cost Explorer data that can lag by up to 24 hours, so an anomaly from S9's first day can arrive late in the session or after it; `evaluate.py anomalies` reads it later.

S8d runs in all three sessions, about 2 h each, because TEST still needs the full 1 h window before a running instance is judged: about USD 0.70 against the plan's "under 0.50" line. In Sessions 2 and 3 it is switched off once its approval request arrives and is not approved: the request, with its local-data warning, is the result (never an automatic stop). Approving it would only repeat S1's stop.

Change 2026-12-05 (Session 2, open issue 30): the planned S8d switch-off by stack update (`--rds --dns --no-estate`) failed and rolled back, because by then the framework had released S3 and CloudFormation could not resolve the S3AllocationId output ("Address '18.138.14.100' not found"). The stack was left UPDATE_ROLLBACK_COMPLETE with nothing changed. Once the framework has acted on stack resources, a scenario-stack update can no longer succeed, so in Sessions 2 and 3 S8d is terminated directly with `aws ec2 terminate-instances` (the estate file and the scoring are unaffected). teardown-scenarios.sh still deleted the stack cleanly with S3, S2, S8d and S4 already gone.

Total for the three sessions is about USD 8; December's spend is expected to trip the 50% and probably 80% alerts of the USD 10 budget.

### 15.3 Ground truth and scoring (decision 2)

scenarios/ground-truth.csv holds one row per labelled pair plus the negative controls and outcome checks. Columns: scenario (the label estate.py gives the resource: S1, S1r, "S1n root" and so on), kind, region, waste_type, label (positive, negative, outcome, anomaly, optimizer), source (live, unit), checks, expect_DRY_RUN, expect_APPROVAL, expect_ACTIVE, note.

| Rows | Content |
| --- | --- |
| Positive pairs, live (11 in a full session) | S1 ec2-idle and untagged, S1r untagged, S2 ebs-unattached, S3 and S3n eip-unassociated, S4 rds-idle and untagged, S6 ebs-unattached, S7 ec2-idle (as EXCLUDED), S8d ec2-idle |
| Negative controls (any record on them is a false positive) | S1n, S2n, S9 and the root volumes of S1n, S7, S8d and S9 |
| Attribute checks on positive pairs, scored apart from the pairs | S1 storage_class=ebs; S3 dns_referenced=false and S3n true; S7 status=EXCLUDED; S8d storage_class=local-nvme |
| Outcome rows | S4e (stop_cycles>=1, then snapshot-and-delete through approval), S5 (CostCenter=unassigned on S1, S1r and S4 in one remediator run), S9 (one cost anomaly, may not fire) |
| Unit row | S8 (instance-store root, moto): tests/test_scanner_ec2.py::test_instance_store_root_is_classified and tests/test_remediator_actions.py::test_instance_store_root_is_never_stopped. Reported beside the live figures, not inside them: a mocked pass cannot fail the way a live one can |
| Optimizer rows | Section 15.7 |

Expected outcomes are written as the action codes evaluate.py reads from the remediator's audit records: tag, stop:auto, stop:approved, request:<planned action>, snapshot:approved, delete-volume, release:approved, delete-rds:approved, plus "alert" (alerted, no action), "untouched" (neither) and "n/a". For example S2 in ACTIVE is request:snapshot-and-delete+snapshot:approved+delete-volume, because AllowAutoDestructive=false keeps the approval gate (R3) and the delete waits for the snapshot (R4). A positive row passes when the pair was alerted and its set of action codes equals the expected set. Housekeeping actions (sweep-reset, resolved-on-recheck and similar) are listed but do not count.

Scoring rules:

- A pair is flagged when the state table holds a record for an estate resource and that waste type, with first_seen up to the capture. Every session's resources have new IDs (the database has no fixed identifier, Section 14.6), so no record from an earlier session can match. The capture runs before teardown, so a record written during teardown (teardown can briefly leave S2n detached) is never scored.
- An EXCLUDED record counts as flagged: the scanners write EXCLUDED only when the waste condition matched (Section 13, exclusion choice).
- Precision and recall per session, and pooled over the three sessions by adding their counts.
- A record in the session window for a resource outside the estate is listed, not scored.
- A scenario switched off before the capture (S4, S3n, S8d and S9 in Session 1; S8d in Sessions 2 and 3) is still in that session's estate file, so its pairs are scored.

### 15.4 Time-to-remediation (decision 3)

Measured per scenario from first_seen to the timestamp of the audit record of the action that ended the charge: the stop (EC2, RDS), the tag, the release, the volume delete (not the snapshot), or for S4e the RDS delete. The time is split into the wait before the request (the grace period or the next run), the approval wait (a person), and decision to done (for EBS, the wait for the snapshot to complete). The time from deploy to first_seen is reported too. S4e is measured from its re-alert after the stop, because first_seen is not restarted when a stopped record returns to DETECTED (Section 7). Audit timestamps are the run's start time, so a run's records share one time and their order comes from the sequence number in the key.

Every figure is a TEST-profile measurement. A separate column, computed from the STANDARD parameters and labelled as computed, says what STANDARD would add: 167 h of observation before first_seen for EC2 and RDS, 14 days of EBS grace and 7 days of EIP grace before the request, a 24 h re-check and escalation after 3 stops for S4e, nothing for tagging. STANDARD also runs daily instead of hourly and keeps approval links for 72 h (D8). Computed and measured figures are never added together.

### 15.5 Recovery rate (decision 4)

Per session, per waste type and in total, with the plan's one denominator for every part: the estate file's total_monthly_usd. Removed = est_monthly_saving_usd of the session's estate records that ended REMEDIATED with remediated_at inside the session window. Because every part has the same denominator, the waste types add up to the total. No pooled rate: each session has its own estate. Session 1 is 0% by construction (R1).

Untagged findings count 0 on both sides, as Section 10 already says for savings: tagging gives spend an owner but removes no cost. Beside the rate, as the plan asks, the share detected but not removed: the monthly cost of every detected pair that removes cost and did not end REMEDIATED (alert-only, excluded, open, or removed by the operator when a switch was turned off).

The dashboard's "not removed" figure (reporter, Section 14.5) sums every open record's cost, so an idle instance that is also untagged is counted twice. This is open issue 29: it only inflates the dashboard's not-removed share while untagged findings stay open (DRY_RUN), and the report quotes evaluate.py's figures, not the dashboard's. Changing the reporter is left to a later step if needed.

### 15.6 Framework running cost (decision 5)

The plan's measure is Cost Explorer filtered by Project=finops-framework. Some framework charges may have no resource tag in billing (Config items and Cost Explorer API requests are likely), so the filter alone could understate the cost. Step 5.10 groups by the Project tag for each period and reports three lines: finops-framework (the plan's figure), finops-scenarios, and the untagged spend by service. The untagged spend from services the framework uses is reported as the upper bound. Two periods, in UTC days as Cost Explorer reports them: 1 to 6 Dec 2026 (Profile TEST, hourly runs, scenario sessions running) and 7 to 12 Dec 2026 (STANDARD, daily runs, framework only, after the final deployment on 6 Dec; first planned as 8 to 12 Dec, moved when Session 2 finished a day early). The second is read on 13 Dec, once Cost Explorer has the 12th (its data lags by up to a day). A monthly figure is the period's average daily cost x 365 / 12. Six days is short (D11): charges billed pro rata, such as the two secrets, average correctly, and the weekly reporter's single Cost Explorer call (USD 0.01) falls outside the window, but the result is a monthly figure estimated from measured days, and the report says so. Cost Explorer filters exclude credits (RECORD_TYPE Usage), as the reporter does.

### 15.7 Compute Optimizer agreement (decision 6)

From hour 30 of Session 1, `python scripts/evaluate.py optimizer --session s1-dry-run` runs about every 6 h. It reads S1 and S1n from the estate file and asks Compute Optimizer (ap-southeast-1) for GetEC2InstanceRecommendations and GetIdleRecommendations. The idle API is separate from the rightsizing API, and the rightsizing record also carries its own idle flag, so "S1n is not idle" is checked in both. Each run saves both responses to docs/evidence/phase5/s1-dry-run/optimizer-<UTC time>.json, and a console screenshot is taken when both instances have a finding. The agreement test is fixed in the ground truth: S1 agrees with ec2-idle if its rightsizing finding is anything other than Underprovisioned (most likely Optimized or Overprovisioned), and S1n agrees with no finding if neither API calls it idle. If either instance still has no finding at the 56-hour cap, the result is recorded as absent, not dropped.

### 15.8 Evaluation survey (decision 7)

Section 1.5.1.6 of the IR is kept (confirmed required by the user, 2026-12-02). The survey also serves as the second testing technique the APU guideline asks for in Chapter 5, next to the scenario tests: the System Usability Scale is one of the techniques the guideline names, and it is run with the intended target audience.

| Item | Design |
| --- | --- |
| Questionnaire | Same shape as the IR survey: consent on the first screen; Section A role group (the IR's four groups) and demographics for the appendix; Section B the 10 standard SUS items; Section C six to eight five-point Likert items on relevance, tied to R1, R2, R3, R6, R10, R11 and R13; two open questions. At most 10 minutes. Piloted with two or three people from the target groups |
| What respondents rate | A demo video and the live dashboard. They do not use the approval flow themselves, and the report says so as a limitation of the SUS score |
| Ethics | The APU guideline requires the questions to be verified by the supervisor through the ethics form. The IR's fast-track ethics approval covers this survey (user, 2026-12-02), so that form stays the one in Appendix B |
| Demo video | At most 5 minutes, recorded in Session 2: one-command deploy (shortened), the digest by email and Slack, an approval request, the confirmation page and Approve, the audit record, the dashboard. Approval tokens and the account ID blurred |
| Dashboard link | Safe to share: data.json holds no account ID, ARN or resource ID (checked 2026-12-02 on docs/evidence/data-20261130T112519Z.json) |
| Distribution and timing | The IR's channels and purposive sampling, at least 30 responses. Only people in the IR's four target groups count, as the APU guideline and the IR's sampling rule require. Questionnaire and pilot ready by 6 Dec, sent with the video and dashboard link on 7 Dec, closed on 8 Dec (D11) |

### 15.9 scripts/evaluate.py (Step 5.2, as built)

A live-AWS script like scripts/iam_matrix.py, run with the operator's credentials, read-only. Four subcommands:

| Subcommand | When | What it does |
| --- | --- | --- |
| capture --session NAME [--estate KEY] | End of each session, before teardown-scenarios.sh | Refuses if the home-region finops-scenarios stack is gone. Window start = the earlier of the estate's created_at and the scenario stacks' CreationTime; end = now. Saves the estate file, every state-table record for the estate's resources (one Scan; the table is small), records in the window for resources outside the estate, the remediation-audit/ records of estate resources in the window, the anomalies/ records in the window (the D9 sample marked), and the deployed ModeDeployed, SafetyProfileDeployed and ProfileDeployed outputs, to docs/evidence/phase5/NAME/capture-<UTC time>.json |
| optimizer --session NAME | Session 1, from hour 30 | Section 15.7 |
| anomalies --session NAME | After Session 1, if the S9 anomaly arrives late | Re-reads anomalies/ from the session's window start to now, into anomalies-<UTC time>.json |
| score | Step 5.6, and after any later file | No AWS calls. Newest capture per session folder, plus every anomalies file and the newest optimizer file. Writes docs/evidence/phase5/results.md (detection per session and pooled, pairs, outcomes by mode, time-to-remediation, recovery, snapshot IDs, anomalies, Compute Optimizer agreement, records outside the estate) and results-pairs.csv |

The script imports finops_common from layers/common with bytecode turned off (open issue 27), so it uses the same price formulas and constants as the framework. The ground truth is validated when it is loaded: unknown labels, waste types or action codes, a negative row that expects anything but none, a malformed check or a positive pair listed twice stop the script.

Tests: tests/test_evaluate.py, 39 cases. They cover: the ground truth holding exactly the plan's pairs, negatives and outcome rows; its expectations following the mode table (Section 8); every live label being one estate.py produces from scenarios/template.yaml; bad rows refused; action codes from audit trails; a full APPROVAL session scoring 11 TP, 0 FP, 0 FN with every outcome as expected; a false positive and a missed pair; EXCLUDED as a detection that must stay untouched; a failed attribute check; a DRY_RUN session with S9 (alerts only, recovery 0, the anomaly counted and the sample left out); recovery parts adding up to the total; a remediation outside the window not counted; the time stages for approved, automatic and S4e actions; S5 needing one run; S4e needing its stop cycle; Compute Optimizer agreement and its absence; capture with moto (estate records, outside records, window filter, anomalies, refusal after teardown); the optimizer capture; and score writing both files. 572 tests in total.

Change 2026-12-05, after Session 1 and before any scoring: the = and != checks ignore case, and so does the idle test in the Compute Optimizer agreement. The live API returned the rightsizing finding as OPTIMIZED although its SDK model lists Optimized, so a case-sensitive != would have let an UNDERPROVISIONED finding pass "co_finding!=Underprovisioned". The agreement rule in the ground truth is unchanged, and Session 1's verdict is the same either way (OPTIMIZED is not Underprovisioned). Captures also cut approval_token to its first 6 characters, as the remediator's logs do, so no whole token reaches Git (a token alone cannot approve anything, but a capture is committed). 11 new test cases: 50 in tests/test_evaluate.py, 583 in total.

### 15.10 Cost-benefit (added 2026-12-03, before Session 1)

The IR's SME group named tooling cost as the main barrier to adoption (B2, 6 of 8), and every SME wanted double-digit savings shown before deploying anything (B3, R13). This section sets the framework's running cost against the waste it removes, so one figure answers both. It combines two measures the plan already has, R12 (Section 15.6) and R13 (Section 15.5), so nothing new is measured, and like every other rule here it is fixed before Session 1 runs. The Free Tier credit has expired (D10), so every cost in it is real billed spend.

| Input | Definition |
| --- | --- |
| C, running cost per month | 7 to 12 Dec 2026 (Profile STANDARD, daily runs, framework only), from Step 5.10: the average daily cost x 365 / 12, as a range: low = Project=finops-framework; high = low plus the untagged spend of services the framework uses (Section 15.6). 1 to 6 Dec (TEST, hourly) is reported beside it but not used for C, because TEST runs the scanners and remediator 24 times as often and the scenario sessions overlap it |
| W, waste removed per month | removed_usd of Session 3 (ACTIVE), from evaluate.py score (Section 15.5). Session 2 (APPROVAL) is reported beside it |
| U, one idle instance | S1's stop saving: an idle t3.micro in ap-southeast-1, USD 9.636 a month from the static price table (Section 10) |

Results: W / C at both ends of the C range, and U / C, the number of times one idle t3.micro removed a month covers the framework's running cost. The report states it as a break-even: the framework costs between USD C-low and C-high a month to run; in the ACTIVE session it removed waste worth USD W a month, W / C times its own cost; and removing a single idle t3.micro a month covers that cost U / C times.

Left out of C:

- The scenario estate (Project=finops-scenarios). It is waste created on purpose for the evaluation and is reported separately as evaluation cost.
- One-off costs of building and evaluating the framework (Phases 1 to 5, and any charge for the Amazon Quick account of 6 Dec, D12).

Caveats stated next to the figure:

- W is a monthly run-rate from the price table. The scenario resources lived for hours, so the dollars actually saved during a session are cents.
- The estate is mostly waste by design, so W is far higher than a real account would show (the same reason the recovery rate is inflated, Section 15.5). The claim is a break-even point, that the framework pays for itself once it removes about C / U idle instances' worth of waste a month, not a promised saving for any other account.
- C comes from six days of STANDARD running (D11), not a full month.
- C is for one small account. Config's charge grows with configuration changes, and the scanners' and remediator's API calls grow with regions and resources; the two secrets are a fixed USD 0.80 a month. A larger account would cost more to watch and would also hold more waste.
