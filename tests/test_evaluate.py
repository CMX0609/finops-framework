"""Phase 5 evaluation script and ground truth, Step 5.2 (design document Section 15; pytest + moto)."""
import csv
import datetime as dt
import importlib.util
import json

import boto3
import pytest
import yaml

from conftest import REPO, _CfnLoader, foundation_resource
from finops_common import constants as c

SG, US = "ap-southeast-1", "us-east-1"
T0 = dt.datetime(2026, 12, 3, 7, 20, 0, tzinfo=dt.timezone.utc)      # session start (estate written)

_spec = importlib.util.spec_from_file_location("evaluate", REPO / "scripts" / "evaluate.py")
ev = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ev)

LIVE_POSITIVES = {
    ("S1", "ec2-idle"), ("S1", "untagged"), ("S1r", "untagged"), ("S2", "ebs-unattached"),
    ("S3", "eip-unassociated"), ("S3n", "eip-unassociated"), ("S4", "rds-idle"), ("S4", "untagged"),
    ("S6", "ebs-unattached"), ("S7", "ec2-idle"), ("S8d", "ec2-idle"),
}
NEGATIVES = {"S1n", "S1n root", "S2n", "S7 root", "S8d root", "S9", "S9 root"}

# label -> (kind, region, id) for a full session; S9 only when asked for
RESOURCES = {
    "S1": ("ec2-instance", SG, "i-0s1"), "S1r": ("ebs-volume", SG, "vol-0s1r"),
    "S1n": ("ec2-instance", SG, "i-0s1n"), "S1n root": ("ebs-volume", SG, "vol-0s1nr"),
    "S2": ("ebs-volume", SG, "vol-0s2"), "S2n": ("ebs-volume", SG, "vol-0s2n"),
    "S3": ("elastic-ip", SG, "eipalloc-0s3"), "S3n": ("elastic-ip", SG, "eipalloc-0s3n"),
    "S4": ("rds-instance", SG, "finops-scenarios-s4database-abc"),
    "S6": ("ebs-volume", US, "vol-0s6"),
    "S7": ("ec2-instance", SG, "i-0s7"), "S7 root": ("ebs-volume", SG, "vol-0s7r"),
    "S8d": ("ec2-instance", SG, "i-0s8d"), "S8d root": ("ebs-volume", SG, "vol-0s8dr"),
}
S9 = {"S9": ("ec2-instance", SG, "i-0s9"), "S9 root": ("ebs-volume", SG, "vol-0s9r")}
ARN_FORMAT = {"ec2-instance": "arn:aws:ec2:{r}:111122223333:instance/{i}",
              "ebs-volume": "arn:aws:ec2:{r}:111122223333:volume/{i}",
              "elastic-ip": "arn:aws:ec2:{r}:111122223333:elastic-ip/{i}",
              "rds-instance": "arn:aws:rds:{r}:111122223333:db:{i}"}


def t(minutes):
    return ev.iso(T0 + dt.timedelta(minutes=minutes))


def estate(with_s9=False, total=100.0):
    res = dict(RESOURCES, **(S9 if with_s9 else {}))
    rows = [{"scenario": k, "kind": kind, "region": r, "id": i, "monthly_usd": 1.0}
            for k, (kind, r, i) in res.items()]
    rows.append({"scenario": "S4 storage", "kind": "rds-storage", "region": SG,
                 "id": RESOURCES["S4"][2], "monthly_usd": 2.76})
    return {"created_at": ev.iso(T0), "total_monthly_usd": total, "resources": rows}


def arn(label):
    kind, region, ident = {**RESOURCES, **S9}[label]
    return ARN_FORMAT[kind].format(r=region, i=ident)


def rec(label, waste, status=c.DETECTED, first=40, **attrs):
    return {"resource_arn": arn(label), "waste_type": waste, "scenario": label, "status": status,
            "first_seen": t(first), "region": {**RESOURCES, **S9}[label][1],
            "est_daily_cost_usd": 0.1, **attrs}


class Trail:
    """Audit records in the remediator's shape, numbered per run like the real keys."""

    def __init__(self):
        self.items, self.seq = [], {}

    def add(self, label, waste, minute, action, trigger="schedule", planned=None, run="run1", snapshot=None):
        n = self.seq.get(run, 0)
        self.seq[run] = n + 1
        self.items.append({"key": f"remediation-audit/x/{t(minute)}-{run}-{n:03d}-{label}-{waste}.json",
                           "scenario": label, "resource_arn": arn(label), "waste_type": waste,
                           "timestamp": t(minute), "action": action, "trigger": trigger,
                           "planned_action": planned, "run_id": run, "snapshot_id": snapshot})
        return self


def capture(mode, records, audits, with_s9=False, anomalies=(), total=100.0, end=600):
    return {"window": {"start": ev.iso(T0), "end": t(end)}, "framework": {"ModeDeployed": mode},
            "estate_key": "costs/estate/estate-x.json", "estate": estate(with_s9, total),
            "records": records, "outside_estate": [], "audits": audits, "anomalies": list(anomalies)}


@pytest.fixture(scope="module")
def truth():
    return ev.load_ground_truth()


def approval_session():
    """Everything in APPROVAL going as the ground truth expects."""
    a = Trail()
    # run at 55 (07:15+): untagged alerted and tagged at once, in one run (S5)
    for label, w in (("S1", "untagged"), ("S1r", "untagged"), ("S4", "untagged")):
        a.add(label, w, 55, "alert-only", run="r55")
    for label, w in (("S1", "untagged"), ("S1r", "untagged"), ("S4", "untagged")):
        a.add(label, w, 55, "tagged", run="r55")
    for label, w in (("S2", "ebs-unattached"), ("S3", "eip-unassociated"), ("S3n", "eip-unassociated"),
                     ("S6", "ebs-unattached")):
        a.add(label, w, 55, "alert-only", run="r55")
    # run at 115: EC2 and RDS alerted and requested; volumes and address requested after grace
    for label, w in (("S1", "ec2-idle"), ("S8d", "ec2-idle"), ("S4", "rds-idle")):
        a.add(label, w, 115, "alert-only", run="r115")
    for label, w, p in (("S1", "ec2-idle", "stop"), ("S8d", "ec2-idle", "stop"), ("S4", "rds-idle", "stop"),
                        ("S2", "ebs-unattached", "snapshot-and-delete"), ("S3", "eip-unassociated", "release"),
                        ("S6", "ebs-unattached", "snapshot-and-delete")):
        a.add(label, w, 115, "approval-requested", planned=p, run="r115")
    # decisions (approval handler) at 125-130
    a.add("S1", "ec2-idle", 125, "stopped", trigger="approval-handler", run="d1")
    a.add("S4", "rds-idle", 126, "stopped", trigger="approval-handler", run="d2")
    a.add("S2", "ebs-unattached", 127, "snapshot-started", trigger="approval-handler", run="d3", snapshot="snap-0s2")
    a.add("S3", "eip-unassociated", 128, "released", trigger="approval-handler", run="d4")
    a.add("S6", "ebs-unattached", 129, "snapshot-started", trigger="approval-handler", run="d5", snapshot="snap-0s6")
    # next scheduled run: volumes deleted
    a.add("S2", "ebs-unattached", 175, "volume-deleted", run="r175", snapshot="snap-0s2")
    a.add("S6", "ebs-unattached", 175, "volume-deleted", run="r175", snapshot="snap-0s6")
    # S4e: started by hand, re-alerted, escalation requested and approved
    a.add("S4", "rds-idle", 235, "alert-only", run="r235")
    a.add("S4", "rds-idle", 235, "approval-requested", planned="snapshot-and-delete", run="r235")
    a.add("S4", "rds-idle", 240, "deleted-with-final-snapshot", trigger="approval-handler", run="d6",
          snapshot="finops-final-s4")
    records = [
        rec("S1", "ec2-idle", c.REMEDIATED, 100, storage_class="ebs", remediated_at=t(125), est_monthly_saving_usd=9.64),
        rec("S1", "untagged", c.REMEDIATED, 40, remediated_at=t(55), est_monthly_saving_usd=0),
        rec("S1r", "untagged", c.REMEDIATED, 40, remediated_at=t(55), est_monthly_saving_usd=0),
        rec("S2", "ebs-unattached", c.REMEDIATED, 40, remediated_at=t(175), est_monthly_saving_usd=0.046),
        rec("S3", "eip-unassociated", c.REMEDIATED, 40, dns_referenced=False, remediated_at=t(128),
            est_monthly_saving_usd=3.65),
        rec("S3n", "eip-unassociated", c.DETECTED, 40, dns_referenced=True),
        rec("S4", "rds-idle", c.REMEDIATED, 100, stop_cycles=1, remediated_at=t(240), est_monthly_saving_usd=19.11),
        rec("S4", "untagged", c.REMEDIATED, 40, remediated_at=t(55), est_monthly_saving_usd=0),
        rec("S6", "ebs-unattached", c.REMEDIATED, 40, remediated_at=t(175), est_monthly_saving_usd=0.04),
        rec("S7", "ec2-idle", c.EXCLUDED, 100),
        rec("S8d", "ec2-idle", c.RESOLVED, 100, storage_class="local-nvme"),
    ]
    return records, a.items


# ------------------------------------------------------------- ground truth ----

def test_script_never_writes_bytecode_into_the_layer():
    src = (REPO / "scripts" / "evaluate.py").read_text(encoding="utf-8")
    assert src.index("sys.dont_write_bytecode = True") < src.index("from finops_common import")


def test_ground_truth_holds_the_plan_pairs(truth):
    live = [x for x in truth if x.source == "live"]
    assert {x.pair for x in live if x.label == "positive"} == LIVE_POSITIVES
    assert {x.scenario for x in live if x.label == "negative"} == NEGATIVES
    assert [(x.scenario, x.label) for x in truth if x.source == "unit"] == [("S8", "positive")]
    assert {x.scenario for x in truth if x.label == "optimizer"} == {"S1", "S1n"}
    assert {x.scenario for x in truth if x.label == "outcome"} == {"S4e", "S5"}


def test_ground_truth_expectations_follow_the_mode_table(truth):
    by = {(x.scenario, x.waste_type, x.label): x.expect for x in truth}
    s1 = by[("S1", "ec2-idle", "positive")]
    assert s1["DRY_RUN"] == "alert" and s1["ACTIVE"] == frozenset({"stop:auto"})
    assert s1["APPROVAL"] == frozenset({"request:stop", "stop:approved"})
    for label in ("S2", "S6"):    # R3 and R4: approval in ACTIVE too, delete after the snapshot
        assert by[(label, "ebs-unattached", "positive")]["ACTIVE"] == frozenset(
            {"request:snapshot-and-delete", "snapshot:approved", "delete-volume"})
    assert by[("S3", "eip-unassociated", "positive")]["ACTIVE"] == frozenset({"request:release", "release:approved"})
    assert set(by[("S3n", "eip-unassociated", "positive")].values()) == {"alert"}
    assert set(by[("S7", "ec2-idle", "positive")].values()) == {"untouched"}
    assert by[("S8d", "ec2-idle", "positive")]["ACTIVE"] == frozenset({"request:stop"})
    assert by[("S4e", "rds-idle", "outcome")]["DRY_RUN"] == "n/a"


def scenario_labels_from_template():
    """Labels scenarios/estate.py would give the template's resources."""
    tpl = yaml.load((REPO / "scenarios" / "template.yaml").read_text(encoding="utf-8"), Loader=_CfnLoader)
    labels = set()
    for res in tpl["Resources"].values():
        tags = {x["Key"]: x["Value"] for x in res.get("Properties", {}).get("Tags", [])}
        name = tags.get("finops-scenario")
        if res["Type"] == "AWS::EC2::Instance":
            labels |= {name, "S1r" if name == "S1" else f"{name} root"}
        elif res["Type"] in ("AWS::EC2::Volume", "AWS::EC2::EIP", "AWS::RDS::DBInstance"):
            labels.add(name)
    return labels


def test_every_live_label_is_one_the_estate_produces(truth):
    produced = scenario_labels_from_template()
    for x in truth:
        if x.source == "live" and x.kind != "group" and x.scenario != "S4e":
            assert x.scenario in produced, x.scenario


@pytest.mark.parametrize("change, message", [
    (lambda r: r.update(expect_ACTIVE="stop:sometimes"), "unknown expected outcome"),
    (lambda r: r.update(label="negative", waste_type="none"), "expects none in every mode"),
    (lambda r: r.update(waste_type="ec2-busy"), "unknown waste type"),
    (lambda r: r.update(checks="dns_referenced~true"), "bad check"),
])
def test_bad_ground_truth_rows_are_refused(tmp_path, change, message):
    rows = list(csv.DictReader(open(ev.GROUND_TRUTH, newline="", encoding="utf-8")))
    change(rows[0])
    path = tmp_path / "gt.csv"
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=ev.COLUMNS)
        w.writeheader()
        w.writerows(rows)
    with pytest.raises(ev.EvaluateError, match=message):
        ev.load_ground_truth(path)


def test_a_positive_pair_listed_twice_is_refused(tmp_path):
    text = ev.GROUND_TRUTH.read_text(encoding="utf-8")
    first = text.splitlines()[1]
    path = tmp_path / "gt.csv"
    path.write_text(text + first + "\n", encoding="utf-8")
    with pytest.raises(ev.EvaluateError, match="listed twice"):
        ev.load_ground_truth(path)


# ------------------------------------------------------------ classification ----

@pytest.mark.parametrize("actions, expected", [
    ([("alert-only", "schedule", None)], (True, set())),
    ([], (False, set())),
    ([("alert-only", "schedule", None), ("stopped", "schedule", None)], (True, {"stop:auto"})),
    ([("approval-requested", "schedule", "stop"), ("stopped", "approval-handler", None)],
     (False, {"request:stop", "stop:approved"})),
    ([("approval-requested", "schedule", "snapshot-and-delete"), ("snapshot-started", "approval-handler", None),
      ("volume-deleted", "schedule", None)],
     (False, {"request:snapshot-and-delete", "snapshot:approved", "delete-volume"})),
    ([("sweep-reset", "schedule", None), ("resolved-on-recheck", "schedule", None)], (False, set())),
    ([("action-failed", "schedule", None), ("rejected", "approval-handler", None)], (False, {"failed", "rejected"})),
])
def test_codes_from_audits(actions, expected):
    audits = [{"action": a, "trigger": tr, "planned_action": p} for a, tr, p in actions]
    alerted, codes = ev.codes_from_audits(audits)
    assert (alerted, set(codes)) == expected


# ------------------------------------------------------------------ scoring ----

def test_full_approval_session_is_all_correct(truth):
    records, audits = approval_session()
    s = ev.score_session("s2-approval", capture("APPROVAL", records, audits), truth)
    assert (len(s.tp), len(s.fp), len(s.fn)) == (11, 0, 0)
    assert s.precision == 1 and s.recall == 1
    assert all(n["passed"] for n in s.negatives) and len(s.negatives) == 5   # no S9 in this session
    assert all(ch["passed"] for p in s.pairs for ch in p["checks"])
    failed = [o for o in s.outcomes if not o["passed"]]
    assert failed == []
    assert {o["scenario"] for o in s.outcomes} >= {"S4e", "S5", "S7", "S3n", "S8d"}
    assert {sn["snapshot_id"] for sn in s.snapshots} == {"snap-0s2", "snap-0s6", "finops-final-s4"}


def test_false_positive_and_missed_pair_change_the_figures(truth):
    records, audits = approval_session()
    records = [r for r in records if r["scenario"] != "S3"] + [rec("S1n", "ec2-idle"), rec("S2n", "ebs-unattached")]
    s = ev.score_session("s2-approval", capture("APPROVAL", records, audits), truth)
    assert (len(s.tp), len(s.fp), len(s.fn)) == (10, 2, 1)
    assert s.precision == pytest.approx(10 / 12) and s.recall == pytest.approx(10 / 11)
    assert {(p["scenario"], p["result"]) for p in s.pairs if p["result"] != "TP"} == {
        ("S3", "FN"), ("S1n", "FP"), ("S2n", "FP")}
    assert {n["scenario"] for n in s.negatives if not n["passed"]} == {"S1n", "S2n"}


def test_excluded_record_is_a_detection_and_must_stay_untouched(truth):
    records, audits = approval_session()
    s = ev.score_session("x", capture("APPROVAL", records, audits), truth)
    s7 = next(o for o in s.outcomes if o["scenario"] == "S7")
    assert ("S7", "ec2-idle") in {(p["scenario"], p["waste_type"]) for p in s.tp} and s7["passed"]
    audits = audits + Trail().add("S7", "ec2-idle", 115, "alert-only").items
    s = ev.score_session("x", capture("APPROVAL", records, audits), truth)
    assert not next(o for o in s.outcomes if o["scenario"] == "S7")["passed"]


@pytest.mark.parametrize("got, op, value, passed", [
    ("EXCLUDED", "=", "EXCLUDED", True), ("local-nvme", "=", "LOCAL-NVME", True),
    ("UNDERPROVISIONED", "!=", "Underprovisioned", False), ("OPTIMIZED", "!=", "Underprovisioned", True),
    (True, "=", "true", True), (False, "=", "true", False), (1, ">=", "1", True), (None, "=", "x", False),
])
def test_checks_ignore_case(got, op, value, passed):
    assert ev.check_value({"k": got} if got is not None else {}, "k", op, value)[0] is passed


def test_attribute_check_failure_is_reported(truth):
    records, audits = approval_session()
    for r in records:
        if r["scenario"] == "S3n":
            r["dns_referenced"] = False
    s = ev.score_session("x", capture("APPROVAL", records, audits), truth)
    s3n = next(p for p in s.pairs if p["scenario"] == "S3n")
    assert s3n["result"] == "TP" and s3n["checks"] == [
        {"check": "dns_referenced=true", "observed": "false", "passed": False}]


def test_dry_run_session_with_s9_alerts_only_and_removes_nothing(truth):
    a = Trail()
    labels = [p for p in LIVE_POSITIVES if p[0] != "S7"]
    for label, w in labels:
        a.add(label, w, 55, "alert-only", run="r55")
    records = [rec(label, w, c.DETECTED) for label, w in labels]
    records += [rec("S7", "ec2-idle", c.EXCLUDED), rec("S4", "rds-idle", c.RESOLVED)]
    records = [r for r in records if not (r["scenario"] == "S4" and r["waste_type"] == "rds-idle"
                                          and r["status"] == c.DETECTED)]
    for r in records:
        r.update({"S3": {"dns_referenced": False}, "S3n": {"dns_referenced": True}}.get(r["scenario"], {}))
        if r["waste_type"] == "ec2-idle":
            r["storage_class"] = "local-nvme" if r["scenario"] == "S8d" else "ebs"
    anomalies = [
        {"sample": True, "unparsed": False, "record": {"anomaly_id": "sample", "subscription_name": "finops-m3-sample"}},
        {"sample": False, "unparsed": False, "record": {"anomaly_id": "a1", "service": "Amazon Elastic Compute Cloud - Compute",
                                                        "region": SG, "impact_usd": 2.9, "sns_timestamp": t(1500)}},
    ]
    s = ev.score_session("s1-dry-run", capture("DRY_RUN", records, a.items, with_s9=True, anomalies=anomalies), truth)
    assert (len(s.tp), len(s.fp), len(s.fn)) == (11, 0, 0)
    assert len(s.negatives) == 7 and all(n["passed"] for n in s.negatives)
    assert all(o["passed"] for o in s.outcomes), [o for o in s.outcomes if not o["passed"]]
    assert "S4e" not in {o["scenario"] for o in s.outcomes}       # n/a in DRY_RUN
    assert next(o for o in s.outcomes if o["waste_type"] == "anomaly")["passed"]
    assert [x["anomaly_id"] for x in s.anomalies] == ["a1"]
    assert s.recovery["removed_usd"] == 0 and s.recovery["rate_pct"] == 0
    # not removed: the 8 detections that remove cost (S7 excluded and S4 removed by the operator
    # included); the 3 untagged findings remove no cost, so they count 0
    per_finding = round(0.1 * 365 / 12, 4)
    assert s.recovery["not_removed_usd"] == pytest.approx(8 * per_finding, abs=1e-3)
    assert s.times == []


def test_recovery_by_waste_type_adds_up_to_the_total(truth):
    records, audits = approval_session()
    s = ev.score_session("x", capture("APPROVAL", records, audits, total=200.0), truth)
    r = s.recovery
    assert r["estate_monthly_usd"] == 200.0
    assert r["removed_usd"] == pytest.approx(9.64 + 0.046 + 3.65 + 19.11 + 0.04)
    assert sum(w["removed_usd"] for w in r["by_waste_type"]) == pytest.approx(r["removed_usd"])
    assert r["rate_pct"] == round(r["removed_usd"] / 200 * 100, 1)
    assert next(w for w in r["by_waste_type"] if w["waste_type"] == "untagged")["removed_usd"] == 0
    # S3n (alert only), S7 (excluded) and S8d (switched off) are detected but not removed
    assert r["not_removed_usd"] == pytest.approx(3 * round(0.1 * 365 / 12, 4), abs=1e-3)


def test_remediation_outside_the_window_is_not_counted(truth):
    records, audits = approval_session()
    for r in records:
        if r["scenario"] == "S3":
            r["remediated_at"] = ev.iso(T0 - dt.timedelta(hours=1))
    s = ev.score_session("x", capture("APPROVAL", records, audits), truth)
    assert next(w for w in s.recovery["by_waste_type"] if w["waste_type"] == "eip-unassociated")["removed_usd"] == 0


def test_time_to_remediation_stages(truth):
    records, audits = approval_session()
    s = ev.score_session("x", capture("APPROVAL", records, audits), truth)
    times = {(x["scenario"], x["waste_type"]): x for x in s.times}
    s2 = times[("S2", "ebs-unattached")]
    assert (s2["deploy_to_first_seen_min"], s2["first_seen_to_request_min"], s2["approval_wait_min"],
            s2["decision_to_done_min"], s2["total_min"]) == (40, 75, 12, 48, 135)
    assert s2["standard_adds"].startswith("+14 d grace")
    assert times[("S1", "untagged")]["total_min"] == 15 and times[("S1", "untagged")]["approval_wait_min"] is None
    s4e = times[("S4e", "rds-idle")]
    assert (s4e["first_seen_to_request_min"], s4e["approval_wait_min"], s4e["total_min"]) == (0, 5, 5)
    assert s4e["start_point"] == "re-alert after the stop"
    assert ("S8d", "ec2-idle") not in times          # requested only, never acted on


def test_active_stop_is_automatic_and_escalation_starts_at_the_re_alert(truth):
    a = Trail()
    a.add("S1", "ec2-idle", 115, "alert-only", run="r115").add("S1", "ec2-idle", 115, "stopped", run="r115")
    a.add("S4", "rds-idle", 115, "alert-only", run="r115").add("S4", "rds-idle", 115, "stopped", run="r115")
    a.add("S4", "rds-idle", 235, "alert-only", run="r235")
    a.add("S4", "rds-idle", 235, "approval-requested", planned="snapshot-and-delete", run="r235")
    a.add("S4", "rds-idle", 250, "deleted-with-final-snapshot", trigger="approval-handler", run="d1")
    records = [rec("S1", "ec2-idle", c.REMEDIATED, 100, storage_class="ebs", remediated_at=t(115)),
               rec("S4", "rds-idle", c.REMEDIATED, 100, stop_cycles=1, remediated_at=t(250))]
    s = ev.score_session("s3-active", capture("ACTIVE", records, a.items), truth)
    out = {(o["scenario"], o["waste_type"]): o for o in s.outcomes}
    assert out[("S1", "ec2-idle")]["passed"] and out[("S4", "rds-idle")]["passed"]
    assert out[("S4e", "rds-idle")]["passed"]
    times = {x["scenario"]: x for x in s.times}
    assert times["S1"]["total_min"] == 15 and times["S1"]["first_seen_to_request_min"] is None
    assert times["S4"]["total_min"] == 15                     # the stop, not the later escalation
    assert times["S4e"]["total_min"] == 15 and times["S4e"]["approval_wait_min"] == 15


def test_s5_needs_all_three_tags_in_one_run(truth):
    records, audits = approval_session()
    s = ev.score_session("x", capture("APPROVAL", records, audits), truth)
    assert next(o for o in s.outcomes if o["scenario"] == "S5")["passed"]
    moved = [dict(a, run_id="r175") if a["scenario"] == "S4" and a["action"] == "tagged" else a for a in audits]
    s = ev.score_session("x", capture("APPROVAL", records, moved), truth)
    assert not next(o for o in s.outcomes if o["scenario"] == "S5")["passed"]


def test_s4e_needs_the_stop_cycle(truth):
    records, audits = approval_session()
    for r in records:
        if r["scenario"] == "S4" and r["waste_type"] == "rds-idle":
            r["stop_cycles"] = 0
    s = ev.score_session("x", capture("APPROVAL", records, audits), truth)
    s4e = next(o for o in s.outcomes if o["scenario"] == "S4e")
    assert not s4e["passed"] and s4e["checks"] == ["stop_cycles>=1: 0"]


# --------------------------------------------------------- Compute Optimizer ----

def test_summarise_optimizer_reads_both_apis():
    arns = {"S1": "arn:i/1", "S1n": "arn:i/2"}
    rightsizing = [{"instanceArn": "arn:i/1", "finding": "Overprovisioned", "findingReasonCodes": ["CPUOverprovisioned"],
                    "idle": "False", "currentInstanceType": "t3.micro",
                    "recommendationOptions": [{"instanceType": "t3.nano"}], "lookBackPeriodInDays": 14.0}]
    idle = [{"resourceArn": "arn:i/1", "finding": "Idle"}]
    out = ev.summarise_optimizer(arns, rightsizing, idle)
    assert out["S1"]["finding"] == "Overprovisioned" and out["S1"]["idle_finding"] == "Idle"
    assert out["S1"]["options"] == ["t3.nano"]
    assert out["S1n"]["finding"] is None and out["S1n"]["idle_finding"] is None


@pytest.mark.parametrize("s1, s1n, expected", [
    ({"finding": "Overprovisioned"}, {"finding": "Optimized", "rightsizing_idle": "False"}, {"S1": True, "S1n": True}),
    ({"finding": "Underprovisioned"}, {"finding": "Optimized", "idle_finding": "Idle"}, {"S1": False, "S1n": False}),
    ({"finding": "Optimized"}, {"finding": "Overprovisioned", "rightsizing_idle": "True"}, {"S1": True, "S1n": False}),
    ({"finding": "Optimized"}, {"finding": None}, {"S1": True, "S1n": None}),
    # the live API answers in capitals (2026-12-05): case must not change the verdict
    ({"finding": "UNDERPROVISIONED"}, {"finding": "OPTIMIZED", "idle_finding": "IDLE"}, {"S1": False, "S1n": False}),
    ({"finding": "OPTIMIZED"}, {"finding": "OPTIMIZED", "rightsizing_idle": "TRUE"}, {"S1": True, "S1n": False}),
    ({"finding": "OPTIMIZED"}, {"finding": "OPTIMIZED", "idle_finding": None}, {"S1": True, "S1n": True}),
])
def test_optimizer_agreement(truth, s1, s1n, expected):
    a = Trail().add("S1", "ec2-idle", 115, "alert-only").items
    records = [rec("S1", "ec2-idle", storage_class="ebs")]
    s = ev.score_session("s1-dry-run", capture("DRY_RUN", records, a, with_s9=True), truth,
                         optimizer={"summary": {"S1": s1, "S1n": s1n}})
    assert {o["scenario"]: o["agrees"] for o in s.optimizer} == expected


class FakeAws(ev.Aws):
    def __init__(self, created=None, mode="DRY_RUN", co=None):
        super().__init__(boto3.session.Session(region_name=SG))
        self._created = created if created is not None else {SG: ev.iso(T0 - dt.timedelta(minutes=15)), US: None}
        self._mode, self._co = mode, co

    def outputs(self, stack, region=SG):
        if stack == ev.FOUNDATION_STACK:
            return {"ReportsBucketName": "reports", "AuditBucketName": "audit",
                    "StateTableName": "finops-resource-state"}
        return {"ModeDeployed": self._mode, "SafetyProfileDeployed": "LAB", "ProfileDeployed": "TEST"}

    def created(self, stack, region):
        return self._created.get(region)

    def account_id(self):
        return "111122223333"

    def client(self, service, region=SG):
        if service == "compute-optimizer":
            return self._co
        return super().client(service, region)


@pytest.fixture
def buckets(state_table):
    s3 = boto3.client("s3", region_name=SG)
    for b in ("reports", "audit"):
        s3.create_bucket(Bucket=b, CreateBucketConfiguration={"LocationConstraint": SG})
    s3.put_object(Bucket="reports", Key="costs/estate/estate-20261203T072000Z.json",
                  Body=json.dumps(estate()).encode())
    return s3


def put_audit(s3, when, label, waste, action):
    key = (f"remediation-audit/year={when:%Y}/month={when:%m}/day={when:%d}/{when:%Y%m%dT%H%M%SZ}-run-000-"
           f"{RESOURCES[label][2]}-{waste}.json")
    s3.put_object(Bucket="audit", Key=key, Body=json.dumps(
        {"resource_arn": arn(label), "waste_type": waste, "timestamp": ev.iso(when), "action": action,
         "trigger": "schedule"}).encode())


def test_capture_keeps_the_estate_records_audits_and_anomalies(buckets, state_table, tmp_path, monkeypatch):
    monkeypatch.setattr(ev, "EVIDENCE", tmp_path)
    monkeypatch.setattr(ev, "REPO", tmp_path)
    state_table.put_item(Item={**{k: v for k, v in rec("S2", "ebs-unattached").items() if k != "scenario"},
                               "est_daily_cost_usd": None})
    state_table.put_item(Item={**{k: v for k, v in rec("S3", "eip-unassociated", c.PENDING_APPROVAL).items()
                                  if k != "scenario"}, "est_daily_cost_usd": None,
                               "approval_token": "abcdef0123456789abcdef0123456789"})
    state_table.put_item(Item={"resource_arn": "arn:aws:ec2:eu-west-1:1:volume/vol-stray", "waste_type": "ebs-unattached",
                               "status": "DETECTED", "first_seen": t(100)})
    state_table.put_item(Item={"resource_arn": "arn:aws:ec2:eu-west-1:1:volume/vol-old", "waste_type": "ebs-unattached",
                               "status": "RESOLVED", "first_seen": "2026-11-23T01:00:00Z"})
    put_audit(buckets, T0 + dt.timedelta(minutes=55), "S2", "ebs-unattached", "alert-only")
    put_audit(buckets, T0 - dt.timedelta(days=1), "S2", "ebs-unattached", "alert-only")        # before the window
    put_audit(buckets, T0 + dt.timedelta(minutes=55), "S3", "eip-unassociated", "alert-only")
    day = T0 + dt.timedelta(hours=20)
    for name, body in (("anomaly-a.json", {"anomaly_id": "a1", "sns_timestamp": ev.iso(day)}),
                       ("anomaly-s.json", {"anomaly_id": "s", "subscription_name": "finops-m3-sample",
                                           "sns_timestamp": ev.iso(day)})):
        buckets.put_object(Bucket="reports", Key=f"anomalies/year=2026/month=12/day=04/{name}",
                           Body=json.dumps(body).encode())
    lines = []
    now = T0 + dt.timedelta(hours=26)
    path, data = ev.capture("s1-dry-run", FakeAws(), now, out=lines.append)
    assert path == tmp_path / "s1-dry-run" / "capture-20261204T092000Z.json" and path.exists()
    assert data["window"] == {"start": ev.iso(T0 - dt.timedelta(minutes=15)), "end": ev.iso(now)}
    assert data["framework"]["ModeDeployed"] == "DRY_RUN"
    assert [(r["scenario"], r["waste_type"]) for r in data["records"]] == [
        ("S2", "ebs-unattached"), ("S3", "eip-unassociated")]
    assert data["records"][1]["approval_token"] == "abcdef..."          # never the whole token
    assert "abcdef0123456789" not in path.read_text(encoding="utf-8")
    assert [r["resource_arn"].rsplit("/", 1)[-1] for r in data["outside_estate"]] == ["vol-stray"]
    assert sorted(a["scenario"] for a in data["audits"]) == ["S2", "S3"]
    assert {a["record"]["anomaly_id"]: a["sample"] for a in data["anomalies"]} == {"a1": False, "s": True}
    assert any("Mode DRY_RUN" in x for x in lines)


def test_capture_refuses_after_teardown(buckets, tmp_path, monkeypatch):
    monkeypatch.setattr(ev, "EVIDENCE", tmp_path)
    with pytest.raises(ev.EvaluateError, match="before teardown"):
        ev.capture("s1-dry-run", FakeAws(created={SG: None, US: None}), T0)
    assert not any(tmp_path.iterdir())


def test_session_names_are_checked():
    with pytest.raises(ev.EvaluateError):
        ev.check_session("S1 dry run")


class FakeCo:
    def get_ec2_instance_recommendations(self, instanceArns):
        assert sorted(instanceArns) == sorted(
            [f"arn:aws:ec2:{SG}:111122223333:instance/i-0s1", f"arn:aws:ec2:{SG}:111122223333:instance/i-0s1n"])
        return {"instanceRecommendations": [{"instanceArn": instanceArns[0], "finding": "Overprovisioned"}],
                "ResponseMetadata": {}}

    def get_idle_recommendations(self, resourceArns):
        return {"idleRecommendations": []}


def test_optimizer_capture_uses_the_estate_instances(buckets, truth, tmp_path, monkeypatch):
    monkeypatch.setattr(ev, "EVIDENCE", tmp_path)
    monkeypatch.setattr(ev, "REPO", tmp_path)
    lines = []
    path, summary = ev.capture_optimizer("s1-dry-run", FakeAws(co=FakeCo()), T0, truth, out=lines.append)
    assert set(summary) == {"S1", "S1n"} and path.exists()
    assert "ResponseMetadata" not in json.loads(path.read_text())["raw"]["rightsizing"]
    assert any("run again" in x for x in lines)


def test_score_writes_results_for_every_session(truth, tmp_path):
    records, audits = approval_session()
    for name, mode, recs, auds in (("s2-approval", "APPROVAL", records, audits), ("s1-dry-run", "DRY_RUN", [], [])):
        folder = tmp_path / name
        folder.mkdir()
        cap = capture(mode, recs, auds)
        if mode == "DRY_RUN":
            cap["window"]["start"] = ev.iso(T0 - dt.timedelta(days=2))
        (folder / "capture-20261203T120000Z.json").write_text(json.dumps(cap), encoding="utf-8")
    lines = []
    scores = ev.score(T0, root=tmp_path, out=lines.append)
    assert [x.name for x in scores] == ["s1-dry-run", "s2-approval"]          # by session start
    md = (tmp_path / "results.md").read_text(encoding="utf-8")
    assert "| **Pooled** | | 11 | 0 | 11 |" in md and ev.file_sha256(ev.GROUND_TRUTH) in md
    rows = list(csv.DictReader(open(tmp_path / "results-pairs.csv", newline="", encoding="utf-8")))
    assert len(rows) == 22 and {r["result"] for r in rows} == {"TP", "FN"}


def test_score_without_captures_is_an_error(tmp_path):
    with pytest.raises(ev.EvaluateError, match="no captures"):
        ev.score(T0, root=tmp_path)


def test_state_table_fixture_matches_the_foundation():
    # capture() scans the real table; its key schema is the foundation's (D7)
    keys = foundation_resource("ResourceStateTable")["Properties"]["KeySchema"]
    assert [k["AttributeName"] for k in keys] == ["resource_arn", "waste_type"]
