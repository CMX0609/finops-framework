# Step 4.3: finops-reporter, deploy and first live run (2026-11-30)

Design document Section 14.3. Code src/reporter/app.py, tests tests/test_reporter.py (27 cases), template.yaml (function, log group, schedule, alarm, role changes).

## Tests and deploy

| Check | Result |
| --- | --- |
| `python -m pytest -q tests/test_reporter.py tests/test_remediator.py` | 45 passed |
| `python -m pytest -q` | **507 passed** (407.84 s), up from 479: 27 reporter cases + 1 for open issue 18 |
| Pre-check `describe-log-groups --log-group-name-prefix /aws/lambda/finops-reporter` | `[]` |
| Deploy 2026-11-30 19:05 MYT (`DEPLOY_CONFIRM=true ./deploy.sh`), change set 3b3924da-10e0-44e8-a0e7-ed6daeafad20 | + ReportSchedule, ReporterErrorsAlarm, ReporterFunctionEventInvokeConfig, ReporterFunction, ReporterLogGroup; * RemediatorFunction, ReporterRole, SchedulerRole (False); * RemediateSchedule and the five Scan*Schedule (dynamic, False). Foundation no changes. finops-framework UPDATE_COMPLETE, LastUpdatedTime 2026-11-30T11:05:11.283Z |
| `get-function-configuration finops-reporter` | python3.12, arm64, 256 MB, 120 s, finops-common:6, log group /aws/lambda/finops-reporter, DASHBOARD_URL https://dt1x3vdyam2wu.cloudfront.net/, MODE ACTIVE |
| `get-function-event-invoke-config` | MaximumRetryAttempts 0 |
| `get-schedule finops-report` | cron(0 2 ? * MON *), Asia/Kuala_Lumpur, ENABLED, target finops-reporter |
| Alarms | finops-anomaly-processor-errors, finops-remediator-errors, finops-reporter-errors, finops-scanners-errors, finops-slack-notifier-errors: all OK |
| Log group | /aws/lambda/finops-reporter, 30 days (D4 closed) |
| `python scripts/iam_matrix.py --expect-profile LAB` | **334 passed, 0 failed, 0 skipped** (docs/evidence/iam-matrix-LAB-20261130-1924.md and .csv) |

## First live run (manual invoke, 2026-11-30 11:25:19Z = 19:25 MYT)

Return value: run_id 5d0b55d4-9fe, costs_key costs/year=2026/month=11/day=30/ce-20261130T112519Z-5d0b55d4-9fe.json, open 0 / USD 0.00, removed 8 / USD 32.49, anomalies 0, recovery_pct null.

| Check | Result |
| --- | --- |
| costs/ | One file, 29,541 bytes, at the costs_key above |
| `curl -sI <dashboard>/data.json` (twice) | HTTP 200, Content-Type application/json, Cache-Control no-store, X-Cache "Miss from cloudfront" both times (CachingDisabled behaviour) |
| data.json (copy: data-20261130T112519Z.json) | generated_at 2026-11-30T11:25:19Z, ACTIVE / LAB / TEST, price table 2026-11-22. Spend: 90 dates (2026-09-01 to 2026-11-29; Cost Explorer returns every day, zero where nothing was billed), last 7 days USD 0.65, last 30 days USD 0.73, 90 days USD 0.73; top services AWS Config 0.30, AWS Secrets Manager 0.13, Amazon RDS 0.10, EC2 Compute 0.08, S3 0.05, VPC 0.04, EC2 Other 0.01, Lambda 0.01, Other 0.00. Open 0 (USD 0.00); removed 8 (USD 32.49: ec2-idle 9.64, ebs-unattached 0.09, eip-unassociated 3.65, rds-idle 19.11, untagged 3 x 0.00); excluded 2 (USD 0.19, history). Savings cumulative 2026-11-27 USD 32.44, 2026-11-29 USD 32.49. Recovery n/a (no scenario estate recorded). Anomalies 0 distinct, 0 unparsed, 2 sample records left out (finops-m3-sample, open issue 22) |
| Counts vs the table (`dynamodb scan`, admin role) | EXCLUDED 2, REMEDIATED 8, RESOLVED 16, others 0: equal to data.json counts. (The scan printed RESOLVED as 15 + 1 because Windows `--output text` ends the last value with a carriage return, so `uniq` saw two spellings; the total is 16.) |
| Log events | run_start, costs_saved, data_written, summary_sent, run_complete; no errors, no anomaly_keys_truncated |
| Email and Slack | Subject "[finops] Weekly summary - 2026-11-30", identical bodies (screenshots email-weekly-summary-20261130.png, slack-weekly-summary-20261130.png). Every figure matches data.json: 7 days 0.65, 30 days 0.73, open 0 / 0.00, removed 8 / 32.49, excluded 2 / 0.19, the per-type lines, "Recovery rate: n/a (no scenario estate recorded)", "Cost anomalies: 0 distinct", records by status |

Spend is UnblendedCost for RECORD_TYPE Usage, so it is before credits and lags Cost Explorer's usual delay of up to a day. The weekly-summary M4 bullet ("figures matching data.json") is met by this run; the scheduled Monday 02:00 run on 2026-12-07 repeats it without a manual invoke.
