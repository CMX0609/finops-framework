#!/usr/bin/env python3
"""Step 5.10: framework running cost (R12) and cost-benefit (design document 15.6, 15.10).

Run from the repository root (PowerShell, venv). No AWS calls: it reads the
Cost Explorer files saved at Step 5.10 and the scores in results.md.

  python scripts/running_cost.py

Inputs (defaults):
  docs/evidence/phase5/costs/ce-20261201-06-test.json             1-6 Dec, Profile TEST
  docs/evidence/phase5/costs/ce-20261207-12-standard-20261214.json 7-12 Dec, Profile STANDARD
  docs/evidence/phase5/results.md                                 W, removed per month
Each Cost Explorer file is one GetCostAndUsage call: DAILY, UnblendedCost,
RECORD_TYPE Usage (credits excluded), grouped by the Project tag and SERVICE.

Output: docs/evidence/phase5/costs/running-cost.md.

Rules (fixed in the design document before Session 1):
  C low  = Project=finops-framework, average daily cost x 365 / 12.
  C high = C low plus the untagged spend of services the framework uses.
  W      = removed per month in Session 3 (ACTIVE); Session 2 beside it.
  U      = one idle t3.micro in ap-southeast-1, USD 9.636 a month (Section 10).
  Results: W / C and U / C at both ends of the C range, and C / U.
Only the STANDARD period gives C; TEST is reported beside it.
"""
import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
COSTS = REPO / "docs" / "evidence" / "phase5" / "costs"
DEFAULT_TEST = COSTS / "ce-20261201-06-test.json"
DEFAULT_STANDARD = COSTS / "ce-20261207-12-standard-20261214.json"
DEFAULT_RESULTS = REPO / "docs" / "evidence" / "phase5" / "results.md"
DEFAULT_OUT = COSTS / "running-cost.md"

MONTH = 365 / 12
U_IDLE_T3_MICRO = 9.636           # design document Section 10 price table
REPORTER_CE_CALL_USD = 0.01        # one GetCostAndUsage call a week (Saturday 18:00 UTC)
PARTIAL_DAY_SHARE = 0.75           # a day below 75% of the period median is flagged

FRAMEWORK_TAG = "finops-framework"
SCENARIO_TAG = "finops-scenarios"
# Billing names of the services the framework itself uses. Untagged spend in
# these counts towards C high; untagged spend in anything else is listed but
# not counted.
FRAMEWORK_SERVICES = {
    "AWS Lambda", "Amazon Simple Storage Service", "Amazon DynamoDB",
    "Amazon Simple Notification Service", "AWS Secrets Manager", "AmazonCloudWatch",
    "CloudWatch Events", "AWS Config", "AWS Cost Explorer", "Amazon CloudFront",
    "AWS Key Management Service", "Amazon Simple Queue Service", "AWS CloudTrail",
}


def tag_value(key):
    """'Project$finops-framework' -> 'finops-framework'; 'Project$' -> '' (untagged)."""
    return key.split("$", 1)[1] if "$" in key else key


def load_period(path):
    """Cost Explorer file -> (days, {(tag, service): {day: usd}})."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("NextPageToken"):
        raise ValueError(f"{path}: more than one page (NextPageToken present)")
    cells = defaultdict(lambda: defaultdict(float))
    days = []
    for result in data["ResultsByTime"]:
        day = result["TimePeriod"]["Start"]
        days.append(day)
        for group in result.get("Groups", []):
            tag_key, service = group["Keys"]
            cells[(tag_value(tag_key), service)][day] += float(group["Metrics"]["UnblendedCost"]["Amount"])
    return sorted(days), cells


def summarise(days, cells):
    """Daily series and service totals for the three lines the design asks for."""
    def daily(pred):
        return [sum(v.get(d, 0.0) for (tag, svc), v in cells.items() if pred(tag, svc)) for d in days]

    lines = {
        "framework": daily(lambda t, s: t == FRAMEWORK_TAG),
        "untagged_framework": daily(lambda t, s: t == "" and s in FRAMEWORK_SERVICES),
        "untagged_other": daily(lambda t, s: t == "" and s not in FRAMEWORK_SERVICES),
        "scenarios": daily(lambda t, s: t == SCENARIO_TAG),
        "other_tags": daily(lambda t, s: t not in ("", FRAMEWORK_TAG, SCENARIO_TAG)),
    }
    services = defaultdict(float)
    for (tag, svc), v in cells.items():
        services[(tag, svc)] += sum(v.values())
    n = len(days)
    low = sum(lines["framework"]) / n
    high = low + sum(lines["untagged_framework"]) / n
    fw = sorted(lines["framework"])
    median = fw[n // 2] if n % 2 else (fw[n // 2 - 1] + fw[n // 2]) / 2
    partial = [d for d, v in zip(days, lines["framework"]) if median > 0 and v < PARTIAL_DAY_SHARE * median]
    return {"days": days, "lines": lines, "services": dict(services),
            "daily_low": low, "daily_high": high,
            "monthly_low": low * MONTH, "monthly_high": high * MONTH, "partial_days": partial}


def removed_per_month(results_text, session):
    """The Total row's 'Removed (USD/month)' under '### <session> (...)' in results.md."""
    section = re.search(rf"^### {re.escape(session)} .*?(?=^### |\Z)", results_text, re.M | re.S)
    if not section:
        raise ValueError(f"results.md has no section for {session}")
    row = re.search(r"^\| \*\*Total\*\* \| ([0-9.]+) \|", section.group(0), re.M)
    if not row:
        raise ValueError(f"results.md section {session} has no Total row")
    return float(row.group(1))


def benefit(c_low, c_high, w, u=U_IDLE_T3_MICRO):
    return {"w_over_c": (w / c_high, w / c_low), "u_over_c": (u / c_high, u / c_low),
            "c_over_u": (c_low / u, c_high / u)}


def _money(x, places=4):
    return f"{x:.{places}f}"


def render(test, standard, w3, w2, sources):
    b3 = benefit(standard["monthly_low"], standard["monthly_high"], w3)
    b2 = benefit(standard["monthly_low"], standard["monthly_high"], w2)
    ce_month = REPORTER_CE_CALL_USD * 365 / 7 / 12
    out = ["# Step 5.10: framework running cost and cost-benefit", "",
           "Generated by `python scripts/running_cost.py` (no AWS calls). Rules: design document 15.6 and 15.10. "
           "Cost Explorer UnblendedCost, RECORD_TYPE Usage (credits excluded), UTC days. "
           "Every day is still `Estimated: true` until the December bill closes, so these are pre-close figures.", "",
           "Sources: " + ", ".join(f"`{s}`" for s in sources), ""]
    for title, p in (("7-12 Dec 2026, Profile STANDARD (daily runs, framework only): gives C", standard),
                     ("1-6 Dec 2026, Profile TEST (hourly runs, scenario sessions running): reported beside C, not used", test)):
        out += [f"## {title}", "", "| Line | " + " | ".join(p["days"]) + " | Total |",
                "| --- |" + " --- |" * (len(p["days"]) + 1)]
        for key, label in (("framework", "Project=finops-framework"),
                           ("untagged_framework", "Untagged, framework services"),
                           ("untagged_other", "Untagged, other services (not counted)"),
                           ("scenarios", "Project=finops-scenarios (evaluation cost)"),
                           ("other_tags", "Other Project values")):
            vals = p["lines"][key]
            out.append(f"| {label} | " + " | ".join(_money(v) for v in vals) + f" | {_money(sum(vals))} |")
        out += ["", f"- Average per day: low USD {_money(p['daily_low'], 6)}, high USD {_money(p['daily_high'], 6)}",
                f"- Per month (x 365/12): **low USD {_money(p['monthly_low'], 3)}, high USD {_money(p['monthly_high'], 3)}**",
                "- Days below 75% of the period median (incomplete in Cost Explorer?): "
                + (", ".join(p["partial_days"]) if p["partial_days"] else "none"), "",
                "| Project | Service | USD in the period | USD per month (not for scenario spend) |", "| --- | --- | --- | --- |"]
        n = len(p["days"])
        for (tag, svc), v in sorted(p["services"].items(), key=lambda kv: -kv[1]):
            if v >= 0.000005:
                monthly = "-" if tag == SCENARIO_TAG else _money(v / n * MONTH, 4)
                out.append(f"| {tag or '(untagged)'} | {svc} | {_money(v, 6)} | {monthly} |")
        out.append("")
    lo, hi = standard["monthly_low"], standard["monthly_high"]
    out += ["## Cost-benefit (design document 15.10)", "",
            f"- C, running cost: **USD {lo:.3f} to {hi:.3f} a month** (STANDARD, 7-12 Dec).",
            f"- W, waste removed in Session 3 (ACTIVE): USD {w3:.2f} a month (results.md). Session 2 (APPROVAL): USD {w2:.2f}.",
            f"- U, one idle t3.micro: USD {U_IDLE_T3_MICRO:.3f} a month (Section 10).", "",
            "| Result | Session 3 (ACTIVE) | Session 2 (APPROVAL) |", "| --- | --- | --- |",
            f"| W / C | {b3['w_over_c'][0]:.1f} to {b3['w_over_c'][1]:.1f} | {b2['w_over_c'][0]:.1f} to {b2['w_over_c'][1]:.1f} |",
            f"| U / C | {b3['u_over_c'][0]:.2f} to {b3['u_over_c'][1]:.2f} | same |",
            f"| C / U (idle t3.micro a month to break even) | {b3['c_over_u'][0]:.3f} to {b3['c_over_u'][1]:.3f} | same |", "",
            "Caveats (design document 15.10): W is a monthly run-rate from the price table, and the scenario estate is "
            "mostly waste by design, so W is far higher than a real account would show; C comes from six days of "
            "STANDARD running (D11), in one small account.", "",
            f"Outside both windows: the weekly reporter's Cost Explorer call (USD {REPORTER_CE_CALL_USD:.2f}, Saturdays "
            f"18:00 UTC), about USD {ce_month:.3f} a month. With it, C would be USD {lo + ce_month:.3f} to {hi + ce_month:.3f}.", ""]
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--test", default=str(DEFAULT_TEST))
    ap.add_argument("--standard", default=str(DEFAULT_STANDARD))
    ap.add_argument("--results", default=str(DEFAULT_RESULTS))
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    args = ap.parse_args(argv)
    test = summarise(*load_period(args.test))
    standard = summarise(*load_period(args.standard))
    results_text = Path(args.results).read_text(encoding="utf-8")
    w3 = removed_per_month(results_text, "s3-active")
    w2 = removed_per_month(results_text, "s2-approval")
    sources = []
    for s in (args.standard, args.test, args.results):
        p = Path(s).resolve()
        sources.append(str(p.relative_to(REPO)).replace("\\", "/") if p.is_relative_to(REPO) else str(p))
    out = Path(args.out)
    out.write_text(render(test, standard, w3, w2, sources), encoding="utf-8")
    b3 = benefit(standard["monthly_low"], standard["monthly_high"], w3)
    print(f"STANDARD 7-12 Dec: C USD {standard['monthly_low']:.3f} to {standard['monthly_high']:.3f} a month; "
          f"partial days: {', '.join(standard['partial_days']) or 'none'}")
    print(f"TEST 1-6 Dec: USD {test['monthly_low']:.3f} to {test['monthly_high']:.3f} a month (not used for C)")
    print(f"W (Session 3) USD {w3:.2f}: W/C {b3['w_over_c'][0]:.1f} to {b3['w_over_c'][1]:.1f}; "
          f"U/C {b3['u_over_c'][0]:.2f} to {b3['u_over_c'][1]:.2f}")
    shown = out.resolve()
    print(f"Written: {shown.relative_to(REPO) if shown.is_relative_to(REPO) else shown}")
    return 1 if standard["partial_days"] else 0


if __name__ == "__main__":
    sys.exit(main())
