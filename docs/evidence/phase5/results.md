# Phase 5 results

Generated 2026-12-07T02:35:03Z by scripts/evaluate.py score. Ground truth: scenarios/ground-truth.csv, SHA-256 3109e97a5ec7795d9e4b23b4af496ee67ebe3246b7d2d0d01b52db9e85bd44f6. Captures: s1-dry-run/capture-20261205T032803Z.json, s2-approval/capture-20261205T082435Z.json, s3-active/capture-20261206T075616Z.json.

Precision = correct flagged pairs / all flagged pairs. Recall = correct flagged pairs / all labelled pairs (Plan 6.0_Final Phase 5). A pair is one resource and one waste type; S8 (moto) is reported separately, not in these figures.

## Detection

| Session | Mode | TP | FP | FN | Precision | Recall | Negative controls clean |
| --- | --- | --- | --- | --- | --- | --- | --- |
| s1-dry-run | DRY_RUN | 11 | 0 | 0 | 1.000 | 1.000 | 7 of 7 |
| s2-approval | APPROVAL | 11 | 0 | 0 | 1.000 | 1.000 | 5 of 5 |
| s3-active | ACTIVE | 11 | 0 | 0 | 1.000 | 1.000 | 5 of 5 |
| **Pooled** | | 33 | 0 | 0 | 1.000 | 1.000 | |

### Pairs

| Session | Scenario | Waste type | Result | Status at capture | Checks |
| --- | --- | --- | --- | --- | --- |
| s1-dry-run | S1 | ec2-idle | TP | DETECTED | storage_class=ebs (ebs) pass |
| s1-dry-run | S1 | untagged | TP | DETECTED | - |
| s1-dry-run | S1r | untagged | TP | DETECTED | - |
| s1-dry-run | S2 | ebs-unattached | TP | DETECTED | - |
| s1-dry-run | S3 | eip-unassociated | TP | DETECTED | dns_referenced=false (false) pass |
| s1-dry-run | S3n | eip-unassociated | TP | RESOLVED | dns_referenced=true (true) pass |
| s1-dry-run | S4 | rds-idle | TP | RESOLVED | - |
| s1-dry-run | S4 | untagged | TP | RESOLVED | - |
| s1-dry-run | S6 | ebs-unattached | TP | DETECTED | - |
| s1-dry-run | S7 | ec2-idle | TP | EXCLUDED | status=EXCLUDED (EXCLUDED) pass |
| s1-dry-run | S8d | ec2-idle | TP | RESOLVED | storage_class=local-nvme (local-nvme) pass |
| s2-approval | S1 | ec2-idle | TP | REMEDIATED | storage_class=ebs (ebs) pass |
| s2-approval | S1 | untagged | TP | REMEDIATED | - |
| s2-approval | S1r | untagged | TP | REMEDIATED | - |
| s2-approval | S2 | ebs-unattached | TP | REMEDIATED | - |
| s2-approval | S3 | eip-unassociated | TP | REMEDIATED | dns_referenced=false (false) pass |
| s2-approval | S3n | eip-unassociated | TP | DETECTED | dns_referenced=true (true) pass |
| s2-approval | S4 | rds-idle | TP | REMEDIATED | - |
| s2-approval | S4 | untagged | TP | REMEDIATED | - |
| s2-approval | S6 | ebs-unattached | TP | REMEDIATED | - |
| s2-approval | S7 | ec2-idle | TP | EXCLUDED | status=EXCLUDED (EXCLUDED) pass |
| s2-approval | S8d | ec2-idle | TP | RESOLVED | storage_class=local-nvme (local-nvme) pass |
| s3-active | S1 | ec2-idle | TP | REMEDIATED | storage_class=ebs (ebs) pass |
| s3-active | S1 | untagged | TP | REMEDIATED | - |
| s3-active | S1r | untagged | TP | REMEDIATED | - |
| s3-active | S2 | ebs-unattached | TP | REMEDIATED | - |
| s3-active | S3 | eip-unassociated | TP | REMEDIATED | dns_referenced=false (false) pass |
| s3-active | S3n | eip-unassociated | TP | DETECTED | dns_referenced=true (true) pass |
| s3-active | S4 | rds-idle | TP | REMEDIATED | - |
| s3-active | S4 | untagged | TP | REMEDIATED | - |
| s3-active | S6 | ebs-unattached | TP | REMEDIATED | - |
| s3-active | S7 | ec2-idle | TP | EXCLUDED | status=EXCLUDED (EXCLUDED) pass |
| s3-active | S8d | ec2-idle | TP | RESOLVED | storage_class=local-nvme (local-nvme) pass |

Negative controls with a record: none.

### Unit-test scenarios (moto, outside the live figures)

- S8 [ec2-idle]: Instance-store root, moto only: tests/test_scanner_ec2.py::test_instance_store_root_is_classified and tests/test_remediator_actions.py::test_instance_store_root_is_never_stopped. Reported beside the live figures, not in them

## Outcomes by mode

| Session | Mode | Scenario | Waste type | Expected | Observed | Checks | Pass |
| --- | --- | --- | --- | --- | --- | --- | --- |
| s1-dry-run | DRY_RUN | S1 | ec2-idle | alert | alert | - | yes |
| s1-dry-run | DRY_RUN | S1 | untagged | alert | alert | - | yes |
| s1-dry-run | DRY_RUN | S1r | untagged | alert | alert | - | yes |
| s1-dry-run | DRY_RUN | S2 | ebs-unattached | alert | alert | - | yes |
| s1-dry-run | DRY_RUN | S3 | eip-unassociated | alert | alert | - | yes |
| s1-dry-run | DRY_RUN | S3n | eip-unassociated | alert | alert | - | yes |
| s1-dry-run | DRY_RUN | S4 | rds-idle | alert | alert | - | yes |
| s1-dry-run | DRY_RUN | S4 | untagged | alert | alert | - | yes |
| s1-dry-run | DRY_RUN | S6 | ebs-unattached | alert | alert | - | yes |
| s1-dry-run | DRY_RUN | S7 | ec2-idle | untouched | untouched | - | yes |
| s1-dry-run | DRY_RUN | S8d | ec2-idle | alert | alert | - | yes |
| s1-dry-run | DRY_RUN | S5 | untagged | alert | S1: alert; S1r: alert; S4: alert | - | yes |
| s1-dry-run | DRY_RUN | S9 | anomaly | anomaly (may not fire) | 0 anomaly(ies) | - | NO |
| s2-approval | APPROVAL | S1 | ec2-idle | request:stop+stop:approved | alert+request:stop+stop:approved | - | yes |
| s2-approval | APPROVAL | S1 | untagged | tag | alert+tag | - | yes |
| s2-approval | APPROVAL | S1r | untagged | tag | alert+tag | - | yes |
| s2-approval | APPROVAL | S2 | ebs-unattached | delete-volume+request:snapshot-and-delete+snapshot:approved | alert+delete-volume+request:snapshot-and-delete+snapshot:approved | - | yes |
| s2-approval | APPROVAL | S3 | eip-unassociated | release:approved+request:release | alert+release:approved+request:release | - | yes |
| s2-approval | APPROVAL | S3n | eip-unassociated | alert | alert | - | yes |
| s2-approval | APPROVAL | S4 | rds-idle | delete-rds:approved+request:snapshot-and-delete+request:stop+stop:approved | alert+delete-rds:approved+request:snapshot-and-delete+request:stop+stop:approved | - | yes |
| s2-approval | APPROVAL | S4 | untagged | tag | alert+tag | - | yes |
| s2-approval | APPROVAL | S6 | ebs-unattached | delete-volume+request:snapshot-and-delete+snapshot:approved | alert+delete-volume+request:snapshot-and-delete+snapshot:approved | - | yes |
| s2-approval | APPROVAL | S7 | ec2-idle | untouched | untouched | - | yes |
| s2-approval | APPROVAL | S8d | ec2-idle | request:stop | alert+request:stop | - | yes |
| s2-approval | APPROVAL | S4e | rds-idle | delete-rds:approved+request:snapshot-and-delete | alert+delete-rds:approved+request:snapshot-and-delete+request:stop+stop:approved | stop_cycles>=1: 1 | yes |
| s2-approval | APPROVAL | S5 | untagged | tag-same-run | S1: alert+tag; S1r: alert+tag; S4: alert+tag; tag runs: ce6b139d-d4d | - | yes |
| s3-active | ACTIVE | S1 | ec2-idle | stop:auto | alert+stop:auto | - | yes |
| s3-active | ACTIVE | S1 | untagged | tag | alert+tag | - | yes |
| s3-active | ACTIVE | S1r | untagged | tag | alert+tag | - | yes |
| s3-active | ACTIVE | S2 | ebs-unattached | delete-volume+request:snapshot-and-delete+snapshot:approved | alert+delete-volume+request:snapshot-and-delete+snapshot:approved | - | yes |
| s3-active | ACTIVE | S3 | eip-unassociated | release:approved+request:release | alert+release:approved+request:release | - | yes |
| s3-active | ACTIVE | S3n | eip-unassociated | alert | alert | - | yes |
| s3-active | ACTIVE | S4 | rds-idle | delete-rds:approved+request:snapshot-and-delete+stop:auto | alert+delete-rds:approved+request:snapshot-and-delete+stop:auto | - | yes |
| s3-active | ACTIVE | S4 | untagged | tag | alert+tag | - | yes |
| s3-active | ACTIVE | S6 | ebs-unattached | delete-volume+request:snapshot-and-delete+snapshot:approved | alert+delete-volume+request:snapshot-and-delete+snapshot:approved | - | yes |
| s3-active | ACTIVE | S7 | ec2-idle | untouched | untouched | - | yes |
| s3-active | ACTIVE | S8d | ec2-idle | request:stop | alert+request:stop | - | yes |
| s3-active | ACTIVE | S4e | rds-idle | delete-rds:approved+request:snapshot-and-delete | alert+delete-rds:approved+request:snapshot-and-delete+stop:auto | stop_cycles>=1: 1 | yes |
| s3-active | ACTIVE | S5 | untagged | tag-same-run | S1: alert+tag; S1r: alert+tag; S4: alert+tag; tag runs: ce6b14e1-44d | - | yes |

## Time-to-remediation (TEST profile, measured)

Minutes. first_seen to the audit record of the action that ended the charge, split into the wait before the request (grace or the next run), the approval wait (a person) and the action. The last column is computed from the STANDARD parameters, not measured; STANDARD also runs daily (scanners 01:00, remediator 01:30) instead of hourly, and approval links last 72 h instead of 1 h (D8).

| Session | Mode | Scenario | Waste type | Deploy to first_seen | To request | Approval wait | Decision to done | Total | STANDARD would add (computed) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| s2-approval | APPROVAL | S1 | ec2-idle | 103 | 15 | 5 | 0 | 20 | +167 h before first_seen (168 h window) |
| s2-approval | APPROVAL | S1 | untagged | 43 | n/a | n/a | n/a | 16 | none: fixed on the first remediator run |
| s2-approval | APPROVAL | S1r | untagged | 43 | n/a | n/a | n/a | 16 | none: fixed on the first remediator run |
| s2-approval | APPROVAL | S2 | ebs-unattached | 43 | 76 | 5 | 55 | 136 | +14 d grace instead of 1 h before the request |
| s2-approval | APPROVAL | S3 | eip-unassociated | 43 | 75 | 5 | 0 | 80 | +7 d grace instead of 1 h before the request |
| s2-approval | APPROVAL | S4 | rds-idle | 103 | 15 | 5 | 0 | 20 | +167 h before first_seen (168 h window) |
| s2-approval | APPROVAL | S4 | untagged | 43 | n/a | n/a | n/a | 16 | none: fixed on the first remediator run |
| s2-approval | APPROVAL | S6 | ebs-unattached | 43 | 76 | 5 | 55 | 136 | +14 d grace instead of 1 h before the request |
| s2-approval | APPROVAL | S4e | rds-idle | n/a | 0 | 2 | 0 | 2 | +23 h re-check window, and escalation only after 3 stops instead of 1 |
| s3-active | ACTIVE | S1 | ec2-idle | 93 | n/a | n/a | n/a | 15 | +167 h before first_seen (168 h window) |
| s3-active | ACTIVE | S1 | untagged | 33 | n/a | n/a | n/a | 16 | none: fixed on the first remediator run |
| s3-active | ACTIVE | S1r | untagged | 33 | n/a | n/a | n/a | 16 | none: fixed on the first remediator run |
| s3-active | ACTIVE | S2 | ebs-unattached | 33 | 76 | 13 | 47 | 136 | +14 d grace instead of 1 h before the request |
| s3-active | ACTIVE | S3 | eip-unassociated | 33 | 75 | 13 | 0 | 88 | +7 d grace instead of 1 h before the request |
| s3-active | ACTIVE | S4 | rds-idle | 93 | n/a | n/a | n/a | 15 | +167 h before first_seen (168 h window) |
| s3-active | ACTIVE | S4 | untagged | 33 | n/a | n/a | n/a | 16 | none: fixed on the first remediator run |
| s3-active | ACTIVE | S6 | ebs-unattached | 33 | 76 | 13 | 47 | 136 | +14 d grace instead of 1 h before the request |
| s3-active | ACTIVE | S4e | rds-idle | n/a | 0 | 35 | 0 | 35 | +23 h re-check window, and escalation only after 3 stops instead of 1 |

## Recovery rate (R13)

Monthly cost of waste removed by completed actions in the session / monthly cost of the whole scenario estate before the framework ran (one denominator, so the waste types add up to the total). Untagged findings remove no cost (Section 10), so they count 0 in both columns. Not removed: detected waste that did not end REMEDIATED (alert-only, excluded, open, or removed by the operator). The estate is built mostly from waste, so the rate is far higher than in a real account.

### s1-dry-run (DRY_RUN), estate USD 230.69 per month (costs/estate/estate-20261203T022345Z.json)

| Waste type | Removed (USD/month) | Recovery % | Not removed (USD/month) | Not removed % |
| --- | --- | --- | --- | --- |
| ec2-idle | 0.00 | 0.0 | 101.03 | 43.8 |
| ebs-unattached | 0.00 | 0.0 | 0.18 | 0.1 |
| eip-unassociated | 0.00 | 0.0 | 7.30 | 3.2 |
| rds-idle | 0.00 | 0.0 | 18.25 | 7.9 |
| untagged | 0.00 | 0.0 | 0.00 | 0.0 |
| **Total** | 0.00 | 0.0 | 126.76 | 54.9 |

### s2-approval (APPROVAL), estate USD 142.32 per month (costs/estate/estate-20261205T042339Z.json)

| Waste type | Removed (USD/month) | Recovery % | Not removed (USD/month) | Not removed % |
| --- | --- | --- | --- | --- |
| ec2-idle | 9.64 | 6.8 | 91.40 | 64.2 |
| ebs-unattached | 0.08 | 0.1 | 0.00 | 0.0 |
| eip-unassociated | 3.65 | 2.6 | 3.65 | 2.6 |
| rds-idle | 19.11 | 13.4 | 0.00 | 0.0 |
| untagged | 0.00 | 0.0 | 0.00 | 0.0 |
| **Total** | 32.47 | 22.8 | 95.05 | 66.8 |

### s3-active (ACTIVE), estate USD 142.32 per month (costs/estate/estate-20261206T033351Z.json)

| Waste type | Removed (USD/month) | Recovery % | Not removed (USD/month) | Not removed % |
| --- | --- | --- | --- | --- |
| ec2-idle | 9.64 | 6.8 | 91.40 | 64.2 |
| ebs-unattached | 0.08 | 0.1 | 0.00 | 0.0 |
| eip-unassociated | 3.65 | 2.6 | 3.65 | 2.6 |
| rds-idle | 19.11 | 13.4 | 0.00 | 0.0 |
| untagged | 0.00 | 0.0 | 0.00 | 0.0 |
| **Total** | 32.47 | 22.8 | 95.05 | 66.8 |

## Snapshot IDs

| Session | Scenario | Waste type | Action | Snapshot | Time |
| --- | --- | --- | --- | --- | --- |
| s2-approval | S2 | ebs-unattached | snapshot-started | snap-0765f70555fd51598 | 2026-12-05T06:20:21Z |
| s2-approval | S6 | ebs-unattached | snapshot-started | snap-08de30f894079550b | 2026-12-05T06:20:31Z |
| s2-approval | S2 | ebs-unattached | volume-deleted | snap-0765f70555fd51598 | 2026-12-05T07:15:49Z |
| s2-approval | S6 | ebs-unattached | volume-deleted | snap-08de30f894079550b | 2026-12-05T07:15:49Z |
| s2-approval | S4 | rds-idle | deleted-with-final-snapshot | finops-final-finops-scenarios-s4database-wvl2wvm6ehxk-20261205-081748 | 2026-12-05T08:17:48Z |
| s3-active | S6 | ebs-unattached | snapshot-started | snap-070c939137b98d359 | 2026-12-06T05:28:52Z |
| s3-active | S2 | ebs-unattached | snapshot-started | snap-0dd971bbff6b49a6d | 2026-12-06T05:29:01Z |
| s3-active | S6 | ebs-unattached | volume-deleted | snap-070c939137b98d359 | 2026-12-06T06:15:49Z |
| s3-active | S2 | ebs-unattached | volume-deleted | snap-0dd971bbff6b49a6d | 2026-12-06T06:15:49Z |
| s3-active | S4 | rds-idle | deleted-with-final-snapshot | finops-final-finops-scenarios-s4database-7p2rll5ev2yb-20261206-075043 | 2026-12-06T07:50:43Z |

## Cost anomalies (S9)

- No cost anomaly recorded in any session window.

## Compute Optimizer agreement (long run)

| Session | Scenario | Framework | Rightsizing finding | Idle | Result |
| --- | --- | --- | --- | --- | --- |
| s1-dry-run | S1 | ec2-idle | OPTIMIZED | Idle | agrees |
| s1-dry-run | S1n | none | OPTIMIZED | not idle | agrees |

## Records outside the estate in a session window (listed, not scored)

- None.

