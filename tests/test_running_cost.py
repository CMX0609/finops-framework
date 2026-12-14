"""Step 5.10 running cost and cost-benefit (scripts/running_cost.py; no AWS)."""
import importlib.util
import json

import pytest

from conftest import REPO

_spec = importlib.util.spec_from_file_location("running_cost", REPO / "scripts" / "running_cost.py")
rc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rc)


def ce_file(tmp_path, name, days):
    """days: {day: [(project_value, service, usd), ...]} in Cost Explorer's shape."""
    results = []
    for day, groups in days.items():
        results.append({"TimePeriod": {"Start": day, "End": day}, "Estimated": True, "Total": {},
                        "Groups": [{"Keys": [f"Project${tag}", svc],
                                    "Metrics": {"UnblendedCost": {"Amount": str(usd), "Unit": "USD"}}}
                                   for tag, svc, usd in groups]})
    path = tmp_path / name
    path.write_text(json.dumps({"GroupDefinitions": [], "ResultsByTime": results}), encoding="utf-8")
    return path


STANDARD_DAYS = {f"2026-12-{d:02d}": [("finops-framework", "AWS Secrets Manager", 0.026),
                                      ("finops-framework", "Amazon Simple Storage Service", 0.004),
                                      ("", "AWS Lambda", 0.0001),
                                      ("", "AWS Glue", 0.002)] for d in range(7, 13)}

RESULTS_MD = """# Phase 5 results

### s2-approval (APPROVAL), estate USD 142.32 per month (costs/estate/a.json)

| Waste type | Removed (USD/month) | Recovery % | Not removed (USD/month) | Not removed % |
| --- | --- | --- | --- | --- |
| ec2-idle | 9.64 | 6.8 | 91.40 | 64.2 |
| **Total** | 30.00 | 21.1 | 95.05 | 66.8 |

### s3-active (ACTIVE), estate USD 142.32 per month (costs/estate/b.json)

| Waste type | Removed (USD/month) | Recovery % | Not removed (USD/month) | Not removed % |
| --- | --- | --- | --- | --- |
| **Total** | 32.47 | 22.8 | 95.05 | 66.8 |

## Snapshot IDs
"""


def test_tag_value_splits_the_project_key():
    assert rc.tag_value("Project$finops-framework") == "finops-framework"
    assert rc.tag_value("Project$") == ""


def test_lines_and_monthly_range(tmp_path):
    s = rc.summarise(*rc.load_period(ce_file(tmp_path, "s.json", STANDARD_DAYS)))
    assert s["lines"]["framework"] == pytest.approx([0.03] * 6)
    assert s["lines"]["untagged_framework"] == pytest.approx([0.0001] * 6)
    assert s["lines"]["untagged_other"] == pytest.approx([0.002] * 6)   # Glue is listed, not counted
    assert s["monthly_low"] == pytest.approx(0.03 * 365 / 12)
    assert s["monthly_high"] == pytest.approx(0.0301 * 365 / 12)
    assert s["partial_days"] == []


def test_scenario_spend_stays_out_of_c(tmp_path):
    days = {"2026-12-01": [("finops-framework", "AWS Secrets Manager", 0.03),
                           ("finops-scenarios", "Amazon Elastic Compute Cloud - Compute", 3.9),
                           ("", "AWS Config", 0.2)]}
    s = rc.summarise(*rc.load_period(ce_file(tmp_path, "t.json", days)))
    assert s["lines"]["scenarios"] == pytest.approx([3.9])
    assert s["daily_low"] == pytest.approx(0.03)
    assert s["daily_high"] == pytest.approx(0.23)        # Config is a framework service


def test_an_incomplete_last_day_is_flagged(tmp_path):
    days = dict(STANDARD_DAYS)
    days["2026-12-12"] = [("finops-framework", "AWS Secrets Manager", 0.0137)]
    s = rc.summarise(*rc.load_period(ce_file(tmp_path, "p.json", days)))
    assert s["partial_days"] == ["2026-12-12"]


def test_a_second_page_is_refused(tmp_path):
    path = ce_file(tmp_path, "x.json", STANDARD_DAYS)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["NextPageToken"] = "abc"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError):
        rc.load_period(path)


def test_removed_per_month_reads_each_session_total():
    assert rc.removed_per_month(RESULTS_MD, "s3-active") == 32.47
    assert rc.removed_per_month(RESULTS_MD, "s2-approval") == 30.00
    with pytest.raises(ValueError):
        rc.removed_per_month(RESULTS_MD, "s1-dry-run")


def test_benefit_ratios():
    b = rc.benefit(0.9, 1.0, 32.47)
    assert b["w_over_c"] == pytest.approx((32.47, 32.47 / 0.9))
    assert b["u_over_c"] == pytest.approx((9.636, 9.636 / 0.9))
    assert b["c_over_u"] == pytest.approx((0.9 / 9.636, 1.0 / 9.636))


def test_main_writes_the_report_and_returns_0(tmp_path, capsys):
    std = ce_file(tmp_path, "std.json", STANDARD_DAYS)
    tst = ce_file(tmp_path, "tst.json", {"2026-12-01": [("finops-framework", "AWS Secrets Manager", 0.033)]})
    res = tmp_path / "results.md"
    res.write_text(RESULTS_MD, encoding="utf-8")
    out = tmp_path / "running-cost.md"
    assert rc.main(["--standard", str(std), "--test", str(tst), "--results", str(res), "--out", str(out)]) == 0
    text = out.read_text(encoding="utf-8")
    assert f"**low USD {0.03 * 365 / 12:.3f}, high USD {0.0301 * 365 / 12:.3f}**" in text
    assert "| W / C | 35.5 to 35.6 |" in text
    assert "Untagged, other services (not counted)" in text
    assert "partial days: none" in capsys.readouterr().out


def test_main_returns_1_when_a_day_is_incomplete(tmp_path):
    days = dict(STANDARD_DAYS)
    days["2026-12-12"] = [("finops-framework", "AWS Secrets Manager", 0.0137)]
    std = ce_file(tmp_path, "std.json", days)
    res = tmp_path / "results.md"
    res.write_text(RESULTS_MD, encoding="utf-8")
    assert rc.main(["--standard", str(std), "--test", str(std), "--results", str(res),
                    "--out", str(tmp_path / "o.md")]) == 1
