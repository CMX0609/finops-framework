# Step 4.7: framework delete and redeploy (2026-12-01, 21:20-23:48 MYT)

Design document 14.6 (Step 4.7). M4 bullets 1 and 2. Two delete-and-redeploy cycles: the first shows that the framework comes back with no console step and that the foundation's records and subscriptions survive; the second was run with one approval outstanding, to show that it returns to DETECTED on the first scheduled run because its token is gone.

## Cycle 1: delete and redeploy

| Item | Result |
| --- | --- |
| Last run before the delete | Scheduled remediator run c26b0ec8-547 at 21:15:03 MYT (findings/year=2026/month=12/day=01/run-20261201T131503Z-c26b0ec8-547.jsonl, 0 bytes: nothing to report) |
| Delete | `sam delete --stack-name finops-framework --region ap-southeast-1`. CloudTrail DeleteStack 2026-12-01T21:20:35+08:00 by chai-admin |
| After the delete (state-snapshot-20261201-after-delete.txt, 21:23:56) | finops-framework does not exist. No finops functions, layer, schedules, alarms, log groups or finops-framework roles; finops-approvals not found; the two Lambda subscriptions gone, the two email subscriptions still there. Foundation UPDATE_COMPLETE, LastUpdatedTime 2026-11-30T09:17:27Z (unchanged), 13 exports |
| Redeploy | `DEPLOY_CONFIRM=true ./deploy.sh`. finops-foundation: "No changes to deploy". finops-framework change set efc09ba3-1a7c-4144-9442-fe65b38df972: 61 rows, every one an Add, no Modify or Delete. Executed 21:29:27 MYT, CREATE_COMPLETE. "All finops-alerts subscriptions confirmed", "All finops-approvals subscriptions confirmed". No console step |
| After the redeploy (state-snapshot-20261201-after-redeploy.txt, 21:31:46) | Ten functions on finops-common:9 (logical ID CommonLayere374240cee, the same content hash as :6 and :8, only version). Seven schedules ENABLED (TEST expressions, Asia/Kuala_Lumpur). Five alarms OK. finops-approvals ACTIVE, key token, TTL on expires_at, 0 items. Ten log groups at 30 days. Eleven roles with new suffixes, 38 outputs, parameters equal to samconfig.toml (Mode ACTIVE, SafetyProfile LAB, Profile TEST, RdsEscalateAfterStops 1, EnableSlack true). Remediator role: the same 16 statements. Function URL https://jj2utxw46mjamakpzfkxq5m7lq0dikqk.lambda-url.ap-southeast-1.on.aws/, AuthType NONE, lambda:InvokeFunctionUrl and lambda:InvokeFunction; the remediator's APPROVAL_URL points to it |
| IAM matrix | `python scripts/iam_matrix.py --expect-profile LAB`: 334 passed, 0 failed, 0 skipped against the new role names (iam-matrix-LAB-20261201-2138.md/.csv) |
| First scheduled runs on the rebuilt stack | 22:00: one REPORT line each for finops-scanner-ec2 (9078.68 ms, 138 MB), -ebs (8402.60 ms, 139 MB), -eip (9370.49 ms, 137 MB), -rds (7573.15 ms, 133 MB), -tags (14131.53 ms, 148 MB). 22:15: remediator run a46b0ed6-649, sweep all 0, alerted 1, claimed 0, errors 0. Digest "[finops] 1 new finding - ACTIVE (LAB)" identical by email and in Slack (email-digest-m4-20261201.png, slack-digest-m4-20261201.png): the kept email subscription and the new Slack subscription both deliver. All five alarms OK |

No scheduled time fell inside the gap (21:20:35 to about 21:31), so no run was missed.

## Cycle 2: delete and redeploy with one approval outstanding

| Time (MYT) | Event |
| --- | --- |
| 21:51 | Test volume vol-051a68f5c57e4bd5e (1 GiB gp3, ap-southeast-1a; Name finops-m4-approval, finops-test=true, CostCenter=finops-scenarios, Project=finops-scenarios). finops-scanner-ebs invoked by hand: 22 regions clean, MATCH 1, created:DETECTED 1, first_seen 2026-12-01T13:51:21Z |
| 22:00, 22:15 | Scheduled scan (last_seen 14:00:27Z) and run a46b0ed6-649 (alerted_at 14:15:01Z), as in cycle 1 |
| 22:55:19 | Remediator invoked by hand after the 1-hour TEST grace, run f6230793-ff0: claimed 1, requested 1, errors 0. Record PENDING_APPROVAL, approval_expires_at 15:55:19Z; finops-approvals 1 item. Approval email to the approver, link on jj2utxw46... (email-approval-before-delete-m4-20261201.png). The manual invoke sends the scheduler's payload {"source": "schedule"}, so this run's records say trigger schedule |
| 22:57:26-23:00:20 | state-snapshot-20261201-before-delete-2.txt: PENDING_APPROVAL 1, finops-approvals 1 item, remediation-audit/ 70, findings/ 180, finops-common:9, URL jj2utxw46... The 23:00 schedules still existed; a scanner leaves a PENDING_APPROVAL record to the remediator (state.decide), so last_seen stayed 14:00:27Z |
| 23:03:45 | `sam delete` (CloudTrail DeleteStack 2026-12-01T23:03:45+08:00, chai-admin) |
| 23:06:33 | `DEPLOY_CONFIRM=true ./deploy.sh`: foundation no changes; framework change set c7281891-1b03-4586-8ec4-efc2345923c3, 61 Adds, no Modify or Delete; CREATE_COMPLETE; finops-common:10; ApprovalUrl https://mjqkuihjclw73zp374z32uflce0pvwvv.lambda-url.ap-southeast-1.on.aws/; both subscription checks confirmed |
| 23:10:11 | Record still PENDING_APPROVAL with approval_expires_at 15:55:19Z (state table in the foundation); finops-approvals 0 items (recreated empty) |
| 23:15:49 | **First scheduled run after the redeploy, ce6b0ee4-74d: sweep token_missing 1** (lease_expired, rejection_ended, approval_expired, skipped 0), alerted 0, claimed 1, requested 1, errors 0. Audit record 000: action sweep-reset, PENDING_APPROVAL -> DETECTED, note "sweep returned PENDING_APPROVAL to DETECTED". Audit record 001: approval-requested, DETECTED -> PENDING_APPROVAL, live re-check MATCH (volume still available), link expires 16:15:49Z. alerted_at kept (14:15:01Z), so no second digest. New approval email with a link on mjqkuihj... |
| 23:2x | The 22:55 link: the browser shows `{"Message":null}` from the deleted URL, not the approval page (approval-old-link-dead-m4-20261201.png) |
| 23:25:16 | Approve on the new link: finops-approval-handler decision_accepted, decision approve |
| 23:25:18 | Decision run aa4a03f5-623 (trigger approval-handler): live re-check MATCH, ec2:CreateSnapshot request 63b17a36-6f21-493c-b051-1ba78eb9a524, snap-0209288fad62f8fdb with the volume's four tags, SNAPSHOT_PENDING. Opening the link again shows "Already decided" (approval-new-link-reused-m4-20261201.png) |
| 23:26:40 | Snapshot completed (finops-test=true); remediator invoked by hand, run 4919bd02-509: volumes_deleted 1, errors 0; ec2:DeleteVolume request 52f9a0bd-a34d-4e72-942c-350e046b03af, est_monthly_saving_usd 0.046, REMEDIATED; DescribeVolumes InvalidVolume.NotFound |
| 23:3x | `./teardown-scenarios.sh`: no scenario stacks; deleted EBS snap-0209288fad62f8fdb; final check: stack NONE, EBS 0, RDS 0 in both regions |
| 23:32:42 | state-snapshot-20261201-after-redeploy-2.txt (below) |
| 23:48 | IAM matrix 334 passed, 0 failed, 0 skipped against the third set of role names (iam-matrix-LAB-20261201-2348.md/.csv; the first attempt at 23:3x stopped with TokenRetrievalError, the SSO sign-in had expired; `aws sso login`, then rerun) |

No scheduled time fell inside the gap (23:03:45 to about 23:09). The 22:55 and 23:15 links' token and signature are masked in the screenshots; both tokens are unusable (the first one's table and URL are gone, the second one is used).

## What survived and what was rebuilt

| Item | After delete 21:23 | After redeploy 21:31 | Before 2nd delete 22:57 | After 2nd redeploy 23:32 |
| --- | --- | --- | --- | --- |
| finops-foundation LastUpdatedTime | 2026-11-30T09:17:27Z | same | same | same |
| finops-framework | does not exist | CREATE_COMPLETE 13:29:27Z | same | CREATE_COMPLETE 15:06:33Z |
| State table by status | EXCLUDED 2, REMEDIATED 8, RESOLVED 16 (26; as in STATE before the delete) | same | + PENDING_APPROVAL 1 (27) | EXCLUDED 2, REMEDIATED 9, RESOLVED 16 (27) |
| Email subscriptions | finops-alerts ...:12683cab-5c29-4d85-8976-ebda2ba3e56e, finops-approvals ...:9a17454b-a519-45fb-bdec-fbb379bbf486, both ConfirmationWasAuthenticated=true | same | same | same |
| Lambda subscriptions | none | anomaly-raw ...:7813329a-4bda-437b-bde8-0baec9596d24, alerts (Slack) ...:bf7125b6-2846-4f76-8e0c-4e91d34e8ba6 | same | anomaly-raw ...:8f4570eb-1df3-4cf6-a3b1-f63c8988c65d, alerts (Slack) ...:3f613868-a722-4264-9500-ef0133952ec5 |
| remediation-audit/ objects | 68 | 68 | 70 | 74 |
| findings/ objects | 178 | 178 | 180 | 183 |
| anomalies/, costs/, dashboard/ | 2, 4, 4 | same | same | same |
| Secrets | finops/approval-signing-key (-u7S9Ix), finops/slack-webhook (-v42Kkz) | same | same | same |
| finops-approvals items | table not found | 0 | 1 | 1 (the used token, removed later by TTL) |
| Layer | none | finops-common:9 | :9 | :10 (same logical ID CommonLayere374240cee) |
| Approval URL | none | jj2utxw46... | jj2utxw46... | mjqkuihj... |
| Framework roles | none | 11, second set of suffixes | same | 11, third set |
| Test resources | none | none | vol-051a68f5c57e4bd5e | none |

Nothing is written under the five prefixes except by framework functions (and deploy.sh for dashboard/), so the counts after the first delete are the counts at the delete. Every count only grew: 68 -> 70 -> 74 and 178 -> 180 -> 183 match the runs between (22:15, 22:55, 23:15 with two audit records, the decision run and its findings file, 23:26). The describe-table ItemCount still showed 26 at 23:32: DynamoDB refreshes that figure about every six hours, the status counts come from queries.

## What a framework redeploy loses or changes

- The function URL is new each time, so approval links sent before the delete stop working; the sweep returns those records to DETECTED and the first scheduled run sends a new request on the new URL (shown above).
- CloudWatch log groups are deleted with the stack, so function logs from before the delete are gone. The audit records (S3) and CloudTrail are kept.
- Role names, Lambda subscription ARNs, resource-policy statement IDs and the layer version number change. Layer content does not (same content hash).
- While the framework is absent, finops-anomaly-raw has no subscriber. SNS does not keep messages for a topic with no subscriber, so a Cost Anomaly Detection alert published in that window is lost (open issue 28). The gaps here were about 10 and 5 minutes (DeleteStack to the subscription being created again).
- A scheduled run that falls inside a gap does not run later. None did here.

M4 bullet 1 met: "sam delete of finops-framework, then ./deploy.sh, restores the full framework with no console steps".

M4 bullet 2 met: "After the redeploy, finding history, audit records and email subscriptions are all still there. Any approvals outstanding before the delete return to DETECTED on the first scheduled run, because their tokens are gone".

Cost: one 1 GiB gp3 volume for about 95 minutes and its snapshot for a few minutes, well under USD 0.01.
