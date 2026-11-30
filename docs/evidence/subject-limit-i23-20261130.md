# Open issue 23: SNS subject limit, finops-common 1.4.0 (2026-11-30)

Change: finops-remediator's subjects were cut with `[:100]`, one over SNS's limit ("less than 100 characters long") and counted in characters. They now go through `finops_common.text.sns_subject()`, which keeps a subject to 99 UTF-8 bytes and ends a cut subject with "…". `shorten()` moved into the layer from finops-anomaly-processor. Design document Section 13.13.

## Unit tests

| Check | Result |
| --- | --- |
| New and changed test files (`tests/test_common_text.py`, `tests/test_anomaly_processor.py`, `tests/test_remediator_actions.py`) | 97 passed (114 s) |
| Full suite `python -m pytest -q` | **479 passed** (372.67 s), up from 472 (6 cases moved, 12 + 1 new) |
| `test_long_rds_name_subjects_are_cut_to_99_bytes` on the old remediator code | Fails: subject cut at 100 characters, no "…" (checked before the change was kept) |

## Deploy (2026-11-30 15:27 MYT, `DEPLOY_CONFIRM=true ./deploy.sh`)

- finops-foundation: no changes.
- finops-framework change set ee9958e2-fc79-45c2-93c1-f6b4fd73c318:
  - + CommonLayere374240cee
  - - CommonLayer36e230bb54
  - * the nine functions (Replacement False)
  - * RemediateSchedule, the five Scan*Schedule and SchedulerRole (dynamic, False)
  - * AnomalyProcessorFunctionAnomalyRaw and SlackNotifierFunctionAlerts (AWS::SNS::Subscription, Replacement Conditional)
- Events: only the layer (CREATE), the nine functions (UPDATE) and the old layer (DELETE in cleanup). No events for the schedules, SchedulerRole or the subscriptions.
- Stack UPDATE_COMPLETE, LastUpdatedTime 2026-11-30T07:27:58.176Z. CommonLayerArn arn:aws:lambda:ap-southeast-1:048792022733:layer:finops-common:6. ModeDeployed ACTIVE, SafetyProfileDeployed LAB, ProfileDeployed TEST.
- `list-layer-versions finops-common`: version 6 only (created 2026-11-30T07:28:06.519Z).
- `list-functions`: all nine finops-* functions on finops-common:6. LastModified 07:28:10Z, except the anomaly processor (07:28:16Z) and the remediator (07:28:27Z).

### Subscriptions before and after (Conditional rows)

| Topic | Protocol / endpoint | Subscription ARN (before = after) |
| --- | --- | --- |
| finops-anomaly-raw | lambda / finops-anomaly-processor | ...:finops-anomaly-raw:1cbcfae5-46e1-4518-aecd-6c1f0b854459 |
| finops-alerts | lambda / finops-slack-notifier | ...:finops-alerts:7ed76fce-95de-4e13-b110-fb392851da00 |
| finops-alerts | email / chaimx94666@gmail.com | ...:finops-alerts:12683cab-5c29-4d85-8976-ebda2ba3e56e |

Nothing was replaced. The Conditional rows come from `Endpoint: !GetAtt <Function>.Arn` on a function being modified (open issue 14).

## Live subject check

| Time (UTC) | Event |
| --- | --- |
| 08:09:30Z | Test volume vol-030a0eae4609aaf39 (1 GiB gp3, ap-southeast-1a, tags finops-test=true, CostCenter=finops-scenarios, Name=finops-i23-subject) created. Manual finops-scanner-ebs run: 22 regions clean, 0 failed, created:DETECTED 1 |
| 08:15:04Z | Scheduled remediator run c26b0d30-847: `digest_sent` findings 1, est_monthly_cost_usd 0.096. Record DETECTED, alerted_at 2026-11-30T08:15:04Z |
| 08:15 | Email and Slack #finops-alerts both received the subject **[finops] 1 new finding - ACTIVE (LAB)** with identical bodies (screenshots below) |
| about 08:20Z | Volume deleted (`delete-volume`), before its 1-hour TEST grace ended, so no approval request was sent |

Screenshots: `email-digest-i23-20261130.png`, `slack-digest-i23-20261130.png`.

The cutting itself is proven by the unit tests. No real subject reaches 99 bytes, so a live run can only show that the new code path publishes an unchanged short subject.
