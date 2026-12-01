# Step 4.5: scenario template, M4 check (2026-12-01)

Design document 14.6. Files scenarios/template.yaml, scenarios/estate.py, scenarios/deploy-scenarios.sh, teardown-scenarios.sh, tests/test_scenarios.py.

## Before deploying

| Check | Result |
| --- | --- |
| `aws cloudformation validate-template` (ap-southeast-1) | Valid; parameters IncludeLoad, VpcId, IncludeDnsZone, IncludeNvme, SubnetId, ScenarioSet, IncludeRds, AmiId |
| `python -m pytest -q tests/test_scenarios.py` | 18 passed |
| `python -m pytest -q` | **525 passed** (497.09 s) |
| cfn-lint (workspace) | clean (W1030 off in this template's metadata, see 14.6) |

## Deploy: `./scenarios/deploy-scenarios.sh --rds --dns --nvme --load` (2026-12-01, started after the 16:15 MYT remediator run)

- Default VPC vpc-0a871a0551e45c976, subnet subnet-0727b1b06f72ff469 (ap-southeast-1a). IncludeRds, IncludeDnsZone, IncludeNvme, IncludeLoad all true.
- finops-scenarios in ap-southeast-1 (ScenarioSet=ALL) and in us-east-1 (ScenarioSet=S6_ONLY): both "Successfully created/updated stack".
- Outputs, ap-southeast-1: S1 i-0afb3b99dbd56be1c, S1n i-07de61f3648127223, S7 i-07789b55d2d6839a9, S8d i-0328c3cd44bb53c02, S9 i-09ce92622c615830c, S2 vol-034adde9507c1be2e, S2n vol-0d2a8da414a5c4ff4, S3 13.228.38.156 (eipalloc-0ee735e1f60e79a98), S3n 13.214.19.24, hosted zone Z086076610C73OIFOOJ4D, S4 finops-scenarios-s4database-rbhwg23uurtq. us-east-1: S6 vol-00087e1167fb86711.

### Estate (scenarios/estate.py)

| Scenario | Resource | Detail | USD per month |
| --- | --- | --- | --- |
| S1 / S1n / S7 | i-0afb3b99dbd56be1c / i-07de61f3648127223 / i-07789b55d2d6839a9 | t3.micro | 9.6360 each |
| S8d | i-0328c3cd44bb53c02 | c5d.large | 81.7600 |
| S9 | i-09ce92622c615830c | m5.large | 87.6000 |
| S1r, S1n root, S7 root, S8d root, S9 root | vol-0ea4dfa7b6022df5c, vol-0c0632ca707d598dd, vol-05450117c0407cd5d, vol-01da7ca2d072de607, vol-0ac70a3211089ebc0 | 8 GiB gp3 | 0.7680 each |
| S2 / S2n | vol-034adde9507c1be2e / vol-0d2a8da414a5c4ff4 | 1 GiB gp3 | 0.0960 each |
| S3 / S3n | eipalloc-0ee735e1f60e79a98 / eipalloc-0a19287d21c59f543 | public IPv4 | 3.6500 each |
| S4 | finops-scenarios-s4database-rbhwg23uurtq | db.t4g.micro postgres | 18.2500 |
| S4 storage | same | 20 GiB gp3 | 2.7600 |
| S6 (us-east-1) | vol-00087e1167fb86711 | 1 GiB gp3 | 0.0800 |
| Not priced | S2nAttachment, S3nHostedZone, S3nRecord, ScenarioSecurityGroup | reasons in the file | - |

Total **USD 230.6900 per month**, created_at 2026-12-01T08:23:48Z, price table 2026-11-22, written to costs/estate/estate-20261201T082348Z.json. Equal to the figure worked out by hand before the deploy.

### Resource checks (while deployed)

| Check | Result |
| --- | --- |
| Instances (Project=finops-scenarios, running) | S7, S1n, S1 t3.micro; S8d c5d.large; S9 m5.large. PublicIpAddress None on all five; HttpTokens required on all five; CostCenter missing only on S1 |
| Credit specification (t3.micro) | standard, standard, standard |
| Volumes | Five 8 GiB gp3 roots (in-use, tags inherited, CostCenter missing only on S1's root, S1r); S2 1 GiB gp3 available; S2n 1 GiB gp3 in-use |
| Elastic IPs | S3 13.228.38.156 and S3n 13.214.19.24, AssociationId None |
| Database | db.t4g.micro, postgres, gp3, 20 GiB, PubliclyAccessible False, BackupRetentionPeriod 0, CopyTagsToSnapshot True, managed master secret active |
| Route 53 | A record s3n.finops-scenarios.internal. -> 13.214.19.24 |
| us-east-1 | vol-00087e1167fb86711, 1 GiB gp3, us-east-1a |

### Reporter against the new estate

Manual run 50b1a02f-332 (costs/year=2026/month=12/day=01/ce-20261201T082856Z-50b1a02f-332.json): recovery_pct 0.0 (nothing removed since 08:23:48Z), open 0, removed 8 / USD 32.49. The dashboard and weekly summary now show 0.0% against a USD 230.69 estate until the first Phase 5 session records a newer one.

## Teardown: `./teardown-scenarios.sh` (finished before the 17:00 MYT scan)

- Deleted finops-scenarios in ap-southeast-1 and us-east-1 (both were CREATE_COMPLETE); both "deleted".
- Snapshots tagged finops-test=true: none.
- Final check: ap-southeast-1 and us-east-1 "stack NONE, EBS snapshots 0, RDS snapshots 0"; "Teardown complete".
- Afterwards: instances 0, volumes 0, Elastic IPs 0 (Project=finops-scenarios), hosted zone finops-scenarios.internal 0. The zone existed for minutes, so it is not billed.

The framework did not act on these resources: they were created after the 16:15 run and gone before the 17:00 scan.

M4 bullet met: "The scenario template deploys with ScenarioSet=ALL in ap-southeast-1 and ScenarioSet=S6_ONLY in us-east-1, and teardown-scenarios.sh removes both".
