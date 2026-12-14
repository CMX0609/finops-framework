# Final report evidence map

Status: written 2026-12-06 after commit ac4d621 (all three Phase 5 sessions done, final deployment done); updated 2026-12-07 (S9 final: not detected; D12 Amazon Quick; first scheduled weekly summary); updated 2026-12-09 in the report chat (D13: evaluation survey dropped, testing plan is now black-box scenario testing, white-box unit and IAM testing, and a UAT with three testers; Chapters 1 to 3 revised; Figures 1 and 2 redrawn); updated 2026-12-13 in the report chat (UAT done 11 and 12 Dec; running cost computed from docs/evidence/phase5/costs/; Chapter 5 written); updated 2026-12-14 (UAT testers named, whole form in 5.2.4, per-tester responses in 5.3.9, filled forms in Appendix H; Step 5.10 still due). For the report chat: attach this file and STATE.md. The numbers below are for orientation. The source of truth for every result is docs/evidence/phase5/results.md (regenerate it with `python scripts/evaluate.py score` after any new capture or anomalies file), and for every design decision docs/design-document.md. Section 4 lists what is still to come and which parts it fills.

Chapter outline follows the APU FYP Structure Guidelines (V1, August 2023). Chapter 5 is mapped in full; the other chapters get pointers only.

## 0. Quick reference

| Item | Value | Source |
| --- | --- | --- |
| Account, home region | 048792022733, ap-southeast-1 (us-east-1 for S6 and the M4 clean deploy) | STATE.md, Account |
| Build period | 2026-11-09 to 2026-12-06 (Phases 1 to 4 and the Phase 5 sessions) | STATE.md, Where we are |
| Final submission | 16 Dec 2026 (D11), 15 Dec kept spare | design document Section 12, 15.1 |
| Final deployment | 2026-12-06 16:21 MYT: Mode DRY_RUN, Profile STANDARD, SafetyProfile LAB, RdsEscalateAfterStops 3, layer finops-common:10 | STATE.md, Final deployment |
| Tests | 590 pytest cases (moto, no live AWS) | STATE.md, Repository |
| Deviations from Plan 6.0_Final | D1 to D13 with reasons | design document Section 12, STATE.md Deviations |
| Open issues relevant to the report | 11 (EXCLUDED kept as history), 22 (D9 sample), 29 (dashboard not-removed share), 30 (scenario stack update after framework actions) | STATE.md, Open issues |

Headline Phase 5 results (results.md, generated 2026-12-06T09:02:09Z):

| | DRY_RUN | APPROVAL | ACTIVE | Pooled |
| --- | --- | --- | --- | --- |
| TP / FP / FN | 11 / 0 / 0 | 11 / 0 / 0 | 11 / 0 / 0 | 33 / 0 / 0 |
| Precision, recall | 1.000, 1.000 | 1.000, 1.000 | 1.000, 1.000 | 1.000, 1.000 |
| Negative controls clean | 7 of 7 | 5 of 5 | 5 of 5 | 17 of 17 |
| Outcomes as expected | 12 of 13 (S9 anomaly not detected) | 13 of 13 | 13 of 13 | 38 of 39 |
| Recovery rate (R13) | 0.0% (R1, by design) | 22.8% | 22.8% | per session only |
| Detected but not removed | 54.9% | 66.8% | 66.8% | mostly S8d (never stopped without approval) |
| Estate (USD per month) | 230.69 (with S9) | 142.32 | 142.32 | |

## 1. Chapter 5: Result and Discussion

The guideline asks for: 5.1 Introduction; 5.2 Testing Design / Plan (at least two techniques, a testing template, executed with the intended target audience, at least 3 testers depending on the technique); 5.3 System Testing and Discussion (execution and results of the techniques); 5.4 Summary.

Testing plan (user, 2026-12-09, after D13): three techniques. T1 black-box scenario testing, T2 white-box unit testing (with the IAM matrix), T3 user acceptance testing with three testers from the target groups. The UAT is run for real with the form below; no result is written until the forms are back.

### 5.1 Introduction

What it covers: the evaluation set out in Objective 1.4.4 and Section 1.5.1.6 of the IR, run as Phase 5 of Plan 6.0_Final, compressed into 3 to 6 Dec by the 16 Dec submission (D11).

Sources: Plan 6.0_Final, Phase 5; design document Section 15 introduction; IR Section 1.5.1.6.

### 5.2 Testing design / plan

| Technique | Role | Design and template | Where |
| --- | --- | --- | --- |
| T1. Black-box scenario testing against a pre-registered ground truth | Main technique 1: detection, outcome per mode, time, recovery | Scenario set S1 to S9 (Plan Phase 5 table), three sessions (DRY_RUN, APPROVAL, ACTIVE), the ground truth as the testing template, scoring rules fixed before any run | Plan Phase 5; scenarios/ground-truth.csv; scenarios/template.yaml; design document 15.2 (sessions), 15.3 (ground truth and scoring), 15.4 (time), 15.5 (recovery) |
| T2. White-box unit testing | Main technique 2: the logic of every function without live AWS, including S8 (instance-store root), the status lifecycle, conditional writes, approval tokens and the reporter | pytest with moto, 590 cases; each test names the behaviour it pins; S8 by tests/test_scanner_ec2.py::test_instance_store_root_is_classified and tests/test_remediator_actions.py::test_instance_store_root_is_never_stopped | tests/; pytest.ini; STATE.md Repository |
| T3. User acceptance testing (UAT) | Main technique 3: target users read and act on the outputs (digest by email and Slack, mode, approval email and page, dashboard, weekly summary); replaces the dropped survey (D13) and meets the guideline's "intended target audience, at least 3 testers" | Google Form built from the template (Docs artifact "UAT Form: FinOps Framework", https://claude.ai/artifact/TaCNKHEnqhQswESS4p2cku): consent; Section A profile; Section B six tasks B1 to B6; Section C the 10 SUS items; Section D two open questions | **Done:** three face-to-face sessions on the development laptop with the live inbox, Slack and dashboard, after the demo video: Ng Kah Wai (NKW_CE) 11 Dec 20:00-21:25, Tan Kai Heng (TKH_TECH-MNG) 12 Dec 09:35-10:45, Low Yong Fai (LYF_IT-CONSULT) 12 Dec 17:20-18:40. Responses exported from Google Forms on 13 Dec (CSV). Testers named in the report with their emails, with their verbal agreement (user, 2026-12-14). Ethics: the IR's fast-track approval (user, 2026-12-13) |
| T2, part 2: least-privilege IAM matrix | White-box check of every role (Objective 1, R6): allowed and refused calls under LAB and PRODUCTION | iam simulate-principal-policy, allow and deny lists | scripts/iam_matrix.py; docs/evidence/iam-matrix-LAB-20261201-2348.md (latest LAB), iam-matrix-PRODUCTION-20261128-0151.md (latest PRODUCTION) |
| Supporting: milestone exit checks M1 to M4 | Integration and acceptance checks per phase | Plan exit checks | STATE.md milestone tables; docs/evidence/ (Section 2 below) |
| Supporting: Compute Optimizer cross-check | Independent check on the idle EC2 finding (replaces Trusted Advisor, plan decision 3) | Long run in Session 1, agreement rule in the ground truth | design document 15.7 |

Pre-registration (M5 bullet 1): scenarios/ground-truth.csv committed in 067f3b2 at 2026-12-02 19:17:22 +0800; Session 1's scenario stack created 2026-12-03 10:17:48 MYT (02:17:48Z, capture window start). results.md prints the file's SHA-256 (3109e97a...), so the scored file can be matched to the commit.

Measures, as defined before the sessions (Plan Phase 5 "Measured results"; design document 15.3 to 15.7 and 15.10):

1. Precision and recall over (resource, waste type) pairs
2. Time-to-remediation, first_seen to the action timestamp, by stage
3. Recovery rate per waste type and in total, one denominator (estate total), untagged counted 0
4. Framework running cost by Project tag with an untagged upper bound (done 13 Dec)
5. Agreement with Compute Optimizer
6. UAT results: task completion per task and the SUS score per tester and mean (done)
7. Cost-benefit W / C and U / C (design document 15.10, done 13 Dec)

Testers and audience: T1 and T2 are run by the developer (T1 on live AWS, T2 with moto and the IAM policy simulator); T3 is the step that reaches the target audience: three testers, one from each of three of the four target groups; profiles in Chapter 5 Tables 23 to 25, one table per tester (Appendix G is the IR survey demographics and is unrelated to the UAT).

### 5.3 System testing and discussion

#### 5.3.1 Detection accuracy (R7)

- Evidence: results.md "Detection" and "Pairs"; results-pairs.csv; captures docs/evidence/phase5/s1-dry-run/capture-20261205T032803Z.json, s2-approval/capture-20261205T082435Z.json, s3-active/capture-20261206T075616Z.json (s3-active also holds an earlier capture-20261206T075230Z.json from a second run of capture; the scorer uses the newest).
- Points: 33 of 33 labelled pairs found, 0 false positives, 17 of 17 negative-control checks clean (busy S1n and S9, attached S2n, root volumes). Attribute checks all pass: S3n dns_referenced true and S3 false, S8d storage_class local-nvme, S1 ebs, S7 EXCLUDED.
- S8 (instance-store root) by unit test only, outside the live figures: tests/test_scanner_ec2.py::test_instance_store_root_is_classified and tests/test_remediator_actions.py::test_instance_store_root_is_never_stopped (results.md "Unit-test scenarios").
- Discussion: perfect scores on a small, designed estate (11 pairs a session) say the scanners do what they were built to do; they do not say how the framework would do on an unknown account. Say that plainly.

#### 5.3.2 Outcome per mode (R1, R2, R3, R4, R6 not in scope, R8)

- Evidence: results.md "Outcomes by mode"; the expected codes are in ground-truth.csv.
- DRY_RUN (Session 1): every finding alerted, nothing acted on (R1). Screenshots s1-dry-run/email-digest-s1-1, -s1-2, slack-digest-s1-1, -s1-2 (20261203).
- APPROVAL (Session 2): S1 stop, S4 stop, S2 and S6 snapshot-then-delete, S3 release only after approval (R2); S8d request only, with the local-NVMe warning; S3n alert only (dns_referenced); S7 untouched; S5 tagging of S1, S1r and S4 in one run (R8); S4e: restart, re-check, stop_cycles 1, snapshot-and-delete request, final snapshot (finops-final-...-wvl2wvm6ehxk-20261205-081748). Screenshots s2-approval/ (digests 1 and 2, escalation approval email with the link blacked out, dashboard x2).
- ACTIVE (Session 3): S1 and S4 stopped with no approval (reversible, R3); S2, S6, S3 still behind approval because AllowAutoDestructive=false (R3); RDS deletion always behind approval. Screenshots s3-active/ (digests 1 and 2).
- R4: S2 and S6 volumes deleted only after their snapshots completed (results.md "Snapshot IDs"; snapshots carried finops-test=true and 0 aws: tags, STATE.md Sessions 2 and 3).
- R6 (PRODUCTION profile) was proven in Phase 3 (M3, Step 3.6e) and the IAM matrix, not in Phase 5.
- The one outcome not met: the S9 anomaly, which Cost Anomaly Detection did not raise (5.3.6).

#### 5.3.3 Time-to-remediation

- Evidence: results.md "Time-to-remediation (TEST profile, measured)", with the computed "STANDARD would add" column.
- Headline (minutes from first_seen): ACTIVE stop of S1 and S4: 15, no person involved; APPROVAL stop: 20 (5 of them approval wait); tagging: 16 in both; EBS snapshot-then-delete: 136 (76 to the request, 5 or 13 approval, 47 to 55 waiting for the snapshot); EIP release: 80 to 88; S4e escalation: 2 and 35 minutes from the re-alert (approval wait only).
- Discussion: these are TEST timings (1 h windows, hourly runs). Under STANDARD, detection needs 168 h of observation for EC2 and RDS, EBS waits 14 days and EIP 7 days before a request, runs are daily and approval links last 72 h (design document 15.4, D8). The approval wait is a person and dominates where it applies.

#### 5.3.4 Recovery rate (R13, SME B3 bar of 11% or more)

- Evidence: results.md "Recovery rate (R13)" per session and waste type; reporter run IDs and dashboard screenshots (s1 dashboard-s1-20261205.png, s2 dashboard-s2-1/-2-20261205.png).
- Figures: 22.8% in APPROVAL and ACTIVE (USD 32.47 removed of a USD 142.32 estate): rds-idle 13.4 points, ec2-idle 6.8, eip-unassociated 2.6, ebs-unattached 0.1, untagged 0 by definition. DRY_RUN 0.0% by design.
- Detected but not removed 66.8% (mostly S8d, USD 81.76, which by design is never stopped without approval, plus S7 excluded and S3n alert-only).
- Discussion: double digit, so the SME B3 bar is met, but the estate is built mostly from waste, so the rate is far higher than in a real account (design document 15.5; plan). The dashboard's own "not removed" figure differs (9.3% in Session 2) because it leaves out resources removed by an operator and counts some untagged resources twice (open issue 29); the report quotes evaluate.py.

#### 5.3.5 Agreement with Compute Optimizer

- Evidence: results.md "Compute Optimizer agreement"; s1-dry-run/optimizer-20261204T083703Z.json and -T143246Z.json (INSUFFICIENT_DATA: "Recommendations for this resource are not ready yet"), optimizer-20261205T030807Z.json (findings), optimizer-terminal-s1-20261205.png.
- Figures: findings at about hour 49 of the 56-hour cap. S1: rightsizing OPTIMIZED and the separate idle API says Idle ("idle due to low CPU usage and minimal network activity", max CPU 0.67%), agrees with ec2-idle. S1n: OPTIMIZED, not idle (max CPU 9.76%), agrees with no finding.
- Discussion: the plan expected no Idle finding from a 2-day run; Compute Optimizer gave one anyway, a stronger agreement than required. Note the API returned OPTIMIZED in capitals; evaluate.py compares case-insensitively (design document 15.9).

#### 5.3.6 Cost anomaly (S9)

- Evidence: results.md "Cost anomalies (S9)" (no anomaly in any session window); s1-dry-run/anomalies-20261207T023454Z.json (0 records since 2026-12-03T02:17:48Z); billing-home-20261207.png ("Cost anomalies status (MTD): None detected"); Default-Services-Monitor LastEvaluatedDate 2026-12-07T02:13:43Z (STATE.md Step 5.6 bullet); STATE.md Session 1 (S9 m5.large ran about 24 h on 3 to 4 Dec; Default-Services-Monitor LastEvaluatedDate 2026-12-04T02:27:48Z; 0 anomalies on 4 Dec); dashboard daily-spend spike; the detection path proven end to end with the D9 sample in M3 (docs/evidence/anomaly-m3-20261128-0424.md, email-anomaly-20261129.png, slack-anomaly-20261129.png).
- **Result (final 2026-12-07): not detected.** S9 is the one pre-registered outcome not met (38 of 39 pooled). The monitor evaluated three days after S9 ended and raised no anomaly at all, so the miss is in the managed service, not in the framework's path (SNS, anomaly processor, anomalies/, email and Slack), which the D9 sample proved end to end in M3. The USD 1 alert threshold is not the cause either, because nothing was raised for it to filter. Report it as a limitation of relying on Cost Anomaly Detection in a young, low-spend account, with likely reasons stated as hypotheses, not findings: a spike of about USD 2.88 for one day (design document Section 10, B4), a short spend history (the account dates from November 2026) and an EC2 baseline that already holds the scenario sessions' spend. Possible improvement: a simple threshold alarm on daily spend beside Cost Anomaly Detection (Chapter 6).

#### 5.3.7 Running cost (R12) and cost-benefit

- Method: design document 15.6 (Cost Explorer by Project tag: finops-framework, finops-scenarios, untagged; TEST 1 to 6 Dec, STANDARD 7 to 12 Dec, monthly = daily average x 365 / 12) and 15.10 (C range, W = 22.8% session removal USD 32.47 per month, U = USD 9.636 idle t3.micro; report W / C and U / C as a break-even).
- **Final, Step 5.10 done 14 Dec** (`python scripts/running_cost.py`, docs/evidence/phase5/costs/running-cost.md). The figures drafted into Chapter 5 on 13 Dec came from a read where 12 Dec was still incomplete in Cost Explorer (USD 0.0137 instead of about 0.030), so they understated C by about 9%: **correct Table 29, the R12 row and 5.4.** STANDARD 7-12 Dec (ce-20261207-12-standard-20261214.json): finops-framework USD 0.1784 (Secrets Manager 0.1548, 86.8%; S3 0.0235; DynamoDB 0.00001), untagged framework services USD 0.0005, finops-scenarios 0, no partial day; **C = USD 0.904 to 0.907 a month.** TEST 1-6 Dec (ce-20261201-06-test.json): finops-framework 0.1980, untagged 0.5203 (Config 0.461, Cost Explorer 0.05), finops-scenarios 6.7412; USD 1.00 to 3.64 a month, not used for C. **W / C 35.8 to 35.9** (W = 32.47); **U / C 10.63 to 10.66** (U = 9.636); break-even 0.094 idle t3.micro a month. The weekly reporter's Cost Explorer call falls outside both windows (about USD 0.043 a month; C 0.948 to 0.950 with it). Every day still Estimated (pre-close). R12 (Table 7 wording: near-zero running cost measured from tagged spend): met; most of it is the two Secrets Manager secrets. The 13 Dec read ce-20261207-12-standard.json stays in the repo as evidence of the lag.
- Context for the discussion: the Free Tier credit expired on 2026-11-09 because creating the Organization for IAM Identity Center ends it (D10, AWS Support case 179621297600323), so every figure is real billed spend; November's bill was USD 0.00 (credit covered USD 0.77); the account budget's 50% alert fired on 2026-12-04 at USD 5.20 (docs/evidence/phase5/budget-alert-50pct-20261204.png), most of it the evaluation estate, which is excluded from C.

#### 5.3.8 User acceptance test (T3)

- Method: the UAT form (Docs artifact above), three sessions of 30 to 40 minutes. Materials: s2-approval digest screenshots (B1 to B3), approval email and confirmation page (B4, live under Mode=APPROVAL with a test volume, or the escalation screenshot and the demo recording), the CloudFront dashboard (B5), email-weekly-summary-20261207.png (B6).
- **Done (Chapter 5, 5.2.4 and 5.3.9).** Testers named in session order (2026-12-14 change, verbal agreement): Ng Kah Wai, cloud engineer/DevOps (Cloud Service Deliverer, under 1 year AWS, 18-24); Tan Kai Heng, SME technical lead/manager (DevOps manager, 1-3 years, 25-34); Low Yong Fai, cloud architect/IT consultant (Freelance IT (Cloud) Consultant, 1-3 years, 18-24); all male. Tasks: 18 attempts, 14 completed, 4 with help (B3 all three; B6 Ng Kah Wai), 0 not completed. SUS Ng Kah Wai 67.5, Tan Kai Heng 70.0, Low Yong Fai 62.5, mean 66.7 (Sauro 2011 average 68; Bangor et al. 2009 OK 50.9, Good 71.4). Lowest items C4, C7, C10 (learning). Themes: mode/profile names need a plain meaning; weekly summary text-only; no fresh deploy shown, documentation thin; too few services; Slack not used by every team. 5.2.4 shows the whole form as Figures 58 to 62 (Section 1, A, B, C, D and closing); 5.3.9 has one subsection and one response table per tester (Tables 32 to 34), then Table 35 SUS and Table 36 themes. Appendix H holds one filled response form per tester (Figures H1 to H6, two pages each, transcribed from the Google Form). Appendix G is not used for the UAT. New references: Brooke (1996), Bangor, Kortum and Miller (2009), Sauro (2011).
- The evaluation survey of design document 15.8 was dropped (D13); design document 15.1 (row 5.9) and 15.8 still describe it: update pending.

#### 5.3.8a White-box testing (T2)

- Evidence: 590 pytest cases (`python -m pytest -q`), STATE.md Repository; IAM matrix 334/334 under LAB (iam-matrix-LAB-20261201-2348.md) and the PRODUCTION run (iam-matrix-PRODUCTION-20261128-0151.md).
- Points: what the unit tests cover that the live sessions cannot (S8 instance-store, lost conditional writes, UNKNOWN re-checks, lease expiry, replayed approval links); the matrix proves each role refuses what it should.

#### 5.3.9 Requirement traceability (R1 to R14)

| ID | Proven by (Phase 5 evidence first) |
| --- | --- |
| R1 dry-run default | Session 1 (alerts only); final deployment in DRY_RUN; template default (M3) |
| R2 approval gate | Session 2 approvals and confirmation page; M3 timeout, replay, GET, rejection, missing-token tests (STATE.md M3 table) |
| R3 reversible automatic, permanent gated | Session 3: S1 and S4 stopped automatically; S2, S3, S6 and S4e behind approval |
| R4 snapshot before deletion | S2 and S6: delete after snapshot completion; snapshot IDs in results.md |
| R5 configurable grace per type | Template parameters; TEST vs STANDARD values (design document; final deployment) |
| R6 restricted production profile | M1 and M3 IAM matrix under PRODUCTION; Step 3.6e alert-only check |
| R7 scanners for four waste types | 5.3.1 precision and recall |
| R8 tag enforcement | S5 in one run in Sessions 2 and 3 |
| R9 audit trail in S3 | 31 and 29 audit records in the Session 2 and 3 captures; remediation-audit/ |
| R10 single-command deployment | M4: framework delete and redeploy, us-east-1 clean deploy (docs/evidence/framework-redeploy-m4-20261201.md, us-east-1-clean-deploy-20261201.md) |
| R11 email and instant messaging | Every digest by email and Slack; ticketing future work |
| R12 near-zero running cost | 5.3.7: USD 0.90 to 0.91 a month on STANDARD (0.904 to 0.907), 87% Secrets Manager; met |
| R13 quantified, double-digit savings | 22.8% (5.3.4); dashboard; weekly summary |
| R14 modular components | One function per scanner, shared layer, two stacks (design document) |

#### 5.3.10 Issues found during testing (for an honest discussion)

- Open issue 30: a scenario-stack update fails once the framework has released a resource the stack's outputs read (Session 2, rolled back, nothing changed); S8d was terminated with the CLI instead; teardown unaffected (design document 15.2 change of 2026-12-05).
- evaluate.py fixes made before any scoring: case-insensitive comparison; approval tokens cut to 6 characters in captures (design document 15.9).
- Open issue 29: dashboard "not removed" share differs from evaluate.py.
- D10 (credit expired), D11 (schedule compressed into 3 to 14 Dec) and D12 (Amazon Quick not evaluated: the trial account was deleted in the belief it had no trial; the console didn't show the trial, the sign-up email did).

### 5.4 Summary

Points to close on: T1 met every pre-registered expectation except the S9 anomaly, which Cost Anomaly Detection did not raise; the safety design held in every mode (nothing destructive without approval, nothing at all in DRY_RUN); recovery 22.8% meets the SME B3 bar on a waste-heavy estate; R12 (13 Dec) and the UAT results complete the chapter once their figures are in.

## 2. Evidence index

Phase 5 (docs/evidence/phase5/):

| Folder or file | Contents |
| --- | --- |
| results.md, results-pairs.csv | All scored results (regenerate with `score`) |
| s1-dry-run/ | capture-20261205T032803Z.json; optimizer-*.json (3); optimizer-terminal-s1-20261205.png; email- and slack-digest-s1-1 and -s1-2-20261203.png; dashboard-s1-20261205.png |
| s2-approval/ | capture-20261205T082435Z.json; email- and slack-digest-s2-1 and -s2-2-20261205.png; email-approval-escalation-s2-20261205.png (link blacked out); dashboard-s2-1 and -2-20261205.png |
| s3-active/ | capture-20261206T075616Z.json (and the superseded T075230Z); email- and slack-digest-s3-1 and -s3-2-20261206.png |
| budget-alert-50pct-20261204.png | Budget alert, USD 5.20 of USD 10 |
| s1-dry-run/anomalies-20261207T023454Z.json | Final S9 check: 0 anomaly records |
| email- and slack-weekly-summary-20261207.png | First scheduled weekly summary (02:00 MYT, STANDARD); unsubscribe link blacked out |
| billing-home-20261207.png | Billing home 7 Dec: month-to-date USD 8.03, anomalies none detected, budget alerts 50% and 80% |
| quick/ | Amazon Quick (D12): manifests, subscriptions, AWS services, users (email blacked out), sign-up email (30-day trial), deletion, bill-december-20261207.png (no Quick line) |

Earlier phases (docs/evidence/), useful for Chapters 4 and 5: iam-matrix-LAB-* and iam-matrix-PRODUCTION-* (.md and .csv); email-digest-20261129.png, email-digest-m4-20261201.png, slack-digest-*.png; email-weekly-summary-20261130.png, slack-weekly-summary-20261130.png; dashboard-before-reload and dashboard-after-reload-20261130.png, dashboard-page-20261130.md, data-20261130T112519Z.json; email-approval-before-delete-m4-20261201.png, approval-old-link-dead-m4-20261201.png, approval-new-link-reused-m4-20261201.png; anomaly-m3-20261128-0424.md, email-anomaly-20261129.png, slack-anomaly-20261129.png; framework-redeploy-m4-20261201.md, us-east-1-clean-deploy-20261201.md and its screenshots; scenario-template-m4-20261201.md; reporter-first-run-20261130.md; slack-m3-20261130.md; subject-limit-i23-20261130.md; layer-cache-i27-20261201.md; price-snapshot-20261122.json, pricing-calculator-20261122.pdf; state-snapshot-*.txt.

Not in the repo: the demo video (recorded in Session 2, being edited).

## 2a. Chapter 5 as written (2026-12-13)

Docs artifact "Final Report: Chapter 5 Result and Discussion", https://claude.ai/artifact/JwyKHQEs5p9SpqWN6BFCSW. Structure follows the guideline: 5.1 Introduction; 5.2 Testing Design / Plan (5.2.1 techniques, 5.2.2 black-box, 5.2.3 white-box, 5.2.4 UAT); 5.3 System Testing and Discussion (5.3.1 detection, 5.3.2 outcome per mode, 5.3.3 time, 5.3.4 recovery, 5.3.5 Compute Optimizer, 5.3.6 S9, 5.3.7 running cost, 5.3.8 white-box, 5.3.9 UAT, 5.3.10 traceability, 5.3.11 problems and limitations); 5.4 Summary. Figures 58 to 65 and H1 to H6, Tables 20 to 37 (Tables 23 to 25 are the tester profiles; requirements traceability is Table 37). 2026-12-14: Chapters 1 to 5 no longer cite Plan 6.0_Final, the design document, plan step numbers, open issue numbers or "the IR" (none of these is submitted); they point to the report's own sections instead (Table 2 for phases and milestones, Table 19 for D1 to D13, Chapter 3 for the survey). Unit test counts by area (pytest --collect-only, 590): shared layer 166, scanners 94, remediator 98, approval handler 16, anomaly processor 50, Slack notifier 56, reporter 27, evaluation and tooling 83.

## 3. Pointers for the other chapters

| Chapter | Main sources |
| --- | --- |
| Front matter | Abstract (200 words, up to 6 keywords, SDG mapping) from the headline results above |
| 1 Introduction | **Done 2026-12-09** in docs/report/Chapters 1-3 revised.md (all plan corrections, D10, D12, D13; sections reordered to the guideline: 1.6 Potential Benefit, 1.7 Overview). Figures 1 and 2 redrawn: docs/report/figures/Figure1_Architecture.png, Figure2_Pipeline.png. 1.8.3 actual schedule done 2026-12-10 (Figure_Actual_Gantt.png and Table 2; October = research and redesign, counted in Phase 1; Phase 2 21 to 23 Nov per user) |
| 2 Literature review | **Done 2026-12-09** in docs/report/Chapters 1-3 revised.md (2.1.8 IPv4 billing with Barr (2023), Table 2 EBS 14 days and built rows, Table 3, 2.3.3 as built, Table 5 versions). Three references to add are listed at the end of that file |
| 3 Methodology | IR Chapter 3; correct Section 3.1.3 (SAM from increment one, two stacks); data gathering 3.2 and analysis 3.3 reused from the IR survey. **Done 2026-12-09:** docs/report/Chapters 1-3 revised.md (Chapters 1 to 3, section by section, REVISED or KEEP) |
| 4 Design and implementation | design document Sections 1 to 14 (architecture, state table key schema and GSI as database design, status lifecycle, conditional writes, IAM matrix, scanners, remediator, approval flow, reporter and dashboard, packaging); Plan "Changes from the IR architecture"; deviations D1 to D12; redraw Figures 1 and 2 (plan correction "Architecture, Layer 1"); interface screenshots: dashboard, digest email and Slack, approval email and confirmation page, weekly summary |
| 6 Conclusion | Critical evaluation from Chapter 5; limitations: designed estate, TEST timings, S8 unit-only, single account, open issues 29 and 30, D10, D12 (no Quick evaluation); recommendations: ticketing (R11 future work), multi-account through the region loop (side note 2), Config rule events for event-driven scanning (side note 5), stretch scanners, Trusted Advisor via Business Support+ |
| Appendices | A PPF; B ethics form (the IR's fast-track approval; confirm with the supervisor that it covers the UAT); C log sheets (6 meetings); D A3 poster; E Gantt chart (actual dates: build ahead of plan, then D11); F sample code (for example state.py conditional writes, the remediator's decision flow, evaluate.py scoring); G respondent demographic profile (the IR survey's 33 respondents and the three UAT testers) |

## 4. Still to come, and what each fills

| When | Item | Fills |
| --- | --- | --- |
| Done 7 Dec | `evaluate.py anomalies --session s1-dry-run`, `score` rerun: S9 not detected | 5.3.6, outcomes 38 of 39 |
| Done 6 Dec | Amazon Quick: trial account deleted unused in the belief it had no trial, trial forfeited; M4 bullet 8 met by the deletion (D12, docs/evidence/phase5/quick/) | Chapter 4: Chart.js is the only dashboard; Chapter 6 limitation. No Quick dashboard screenshots exist |
| Done 7 Dec | December bill: no Amazon Quick line among 18 services | D12 and the one-off evaluation cost (15.10) |
| Dropped 9 Dec (D13) | Evaluation survey | Replaced by the UAT |
| Done 11-12 Dec | UAT: three sessions with the form, SUS scoring | 5.2.4, 5.3.9, Appendix H |
| Done 10 Dec | Gantt chart of the actual schedule and its task table | 1.8.3 |
| Done 14 Dec | Step 5.10: C USD 0.904 to 0.907 a month, W / C 35.8 to 35.9, U / C 10.63 to 10.66 (running-cost.md). Chapter 5 Table 29, R12 row and 5.4 to be corrected from the 13 Dec draft | 5.3.7, R12 |
| Optional | Session 3 screenshots of the dashboard, S8d request email and escalation email | 5.3.2 |
| Optional | Demo video, edited (address bar and taskbar removed, approval links blurred) | UAT task B4 (if not live); viva |
