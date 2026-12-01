# Open issue 27: compiled Python in layers/common published a layer (2026-12-01)

## What happened

| Time (MYT) | Event |
| --- | --- |
| 16:23:48 (08:23:48Z) | Step 4.5b: scenarios/estate.py ran (from deploy-scenarios.sh) and imported finops_common straight from layers/common/python without turning bytecode off. Python wrote layers/common/python/finops_common/__pycache__/__init__.cpython-312.pyc (1,348 bytes) and prices.cpython-312.pyc (7,027 bytes), both timestamped 08:23:48Z |
| 16:57:33 | Step 4.6a regression run of plain ./deploy.sh (no confirmation prompt), expected to change nothing. SAM zips layers/common as it is, so the layer differed: change set + CommonLayer5dba52f45e, - CommonLayere374240cee, * the ten functions, the seven schedules and SchedulerRole (dynamic), the two Lambda subscriptions (dynamic, Conditional). Executed: finops-common:7 = the :6 source plus the two .pyc files. No events for the subscriptions |
| 17:0x | All five alarms OK after the 17:00 scan on :7 |

Same Python source, so no change in behaviour; nothing was replaced.

## Fix

- scenarios/estate.py sets `sys.dont_write_bytecode = True` before importing finops_common, as tests/conftest.py already does.
- deploy.sh stops before any deploy if `find layers/common \( -name '__pycache__' -o -name '*.pyc' \)` finds anything, and prints the removal command. It still deletes nothing.
- Tests: tests/test_scenarios.py::test_estate_script_never_writes_bytecode_into_the_layer and tests/test_test_region.py::test_deploy_script_stops_on_compiled_python_in_the_layer. 533 passed.
- Checked in the workspace: the guard trips with a cache and stays quiet without one; running estate.py now leaves no __pycache__.

## Clean redeploy (17:22 MYT)

| Check | Result |
| --- | --- |
| `rm -r layers/common/python/finops_common/__pycache__`, then `find layers/common \( -name '__pycache__' -o -name '*.pyc' \)` | nothing found |
| `DEPLOY_CONFIRM=true ./deploy.sh`, change set ed8e7ecc-e689-440b-87e4-b3c6028a189b | foundation no changes; + CommonLayere374240cee (the logical ID :6 had: SAM derives it from the layer content, so :8 equals :6 byte for byte), - CommonLayer5dba52f45e, * ten functions, seven schedules, SchedulerRole, two subscriptions (Conditional); no subscription events |
| `list-layer-versions finops-common` | 8 only |
| Layer :8 zip (`python -m zipfile -l`) | python/finops_common/ approvals, constants, log, plans, prices, regions, settings, state, text, tokens, __init__ (.py, 11 files); no __pycache__ |
| `list-functions` | all ten finops functions on finops-common:8 |
