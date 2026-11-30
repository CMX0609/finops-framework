"""finops-reporter, Step 4.3 (design document 14.3 and 14.5; pytest + moto, Cost Explorer stubbed)."""
import datetime as dt
import json
from types import SimpleNamespace

import boto3
import pytest

from conftest import framework_resource
from finops_common import constants as c
from finops_common.settings import load_settings
from finops_common.state import StateStore, iso, record_key, to_dynamo
from reporter import app

SG = "ap-southeast-1"
ACCOUNT = "123456789012"
REPORTS = "finops-reports-test"
NOW = dt.datetime(2026, 12, 7, 18, 0, 0, tzinfo=dt.timezone.utc)      # Monday 02:00 MYT
URL = "https://d111111abcdef8.cloudfront.net/"
H = dt.timedelta(hours=1)


def arn(kind, rid):
    return f"arn:aws:ec2:{SG}:{ACCOUNT}:{kind}/{rid}"


class FakeCE:
    """Returns the given pages in turn and records every request."""

    def __init__(self, pages=None, error=None):
        self.pages = list(pages or [{"ResultsByTime": []}])
        self.calls = []
        self.error = error

    def get_cost_and_usage(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return dict(self.pages[len(self.calls) - 1], ResponseMetadata={"RequestId": "x"})


def day_result(day, amounts):
    return {"TimePeriod": {"Start": day, "End": day}, "Total": {},
            "Groups": [{"Keys": [svc], "Metrics": {"UnblendedCost": {"Amount": str(v), "Unit": "USD"}}}
                       for svc, v in amounts.items()],
            "Estimated": False}


@pytest.fixture
def infra(aws, state_table, log):
    sns = boto3.client("sns", region_name=SG)
    sqs = boto3.client("sqs", region_name=SG)
    s3 = boto3.client("s3", region_name=SG)
    topic = sns.create_topic(Name="finops-alerts")["TopicArn"]
    q_url = sqs.create_queue(QueueName="alerts")["QueueUrl"]
    q_arn = sqs.get_queue_attributes(QueueUrl=q_url, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
    sns.subscribe(TopicArn=topic, Protocol="sqs", Endpoint=q_arn)
    s3.create_bucket(Bucket=REPORTS, CreateBucketConfiguration={"LocationConstraint": SG})
    env = app.Env({"REPORTS_BUCKET": REPORTS, "ALERTS_TOPIC_ARN": topic,
                   "STATE_TABLE_NAME": state_table.name, "DASHBOARD_URL": URL})
    return SimpleNamespace(sns=sns, sqs=sqs, s3=s3, env=env, q_url=q_url, table=state_table,
                           store=StateStore(state_table.name, log), log=log)


def settings(**env):
    return load_settings({"AWS_REGION": SG, "PROFILE": "TEST", "MODE": "ACTIVE", **env})


def reporter(infra, ce=None, now=NOW, **env):
    return app.Reporter(settings(**env), infra.env, infra.log, store=infra.store, ce=ce or FakeCE(),
                        s3=infra.s3, sns=infra.sns, now=now, run_id="rep1")


def put(infra, resource_arn, waste, status, **attrs):
    item = {**record_key(resource_arn, waste), "status": status, "region": SG,
            "first_seen": iso(NOW - 48 * H), "last_seen": iso(NOW - H), "consecutive_hits": 1,
            "failure_count": 0, **attrs}
    infra.table.put_item(Item=to_dynamo(item))


def put_json(infra, key, obj):
    infra.s3.put_object(Bucket=REPORTS, Key=key, Body=json.dumps(obj).encode())


def emails(infra):
    msgs = infra.sqs.receive_message(QueueUrl=infra.q_url, MaxNumberOfMessages=10).get("Messages", [])
    return [json.loads(m["Body"]) for m in msgs]


def data_json(infra):
    obj = infra.s3.get_object(Bucket=REPORTS, Key="dashboard/data.json")
    return obj, json.loads(obj["Body"].read())


def keys(infra, prefix):
    return [o["Key"] for o in infra.s3.list_objects_v2(Bucket=REPORTS, Prefix=prefix).get("Contents", [])]


def anomaly(aid, ts, sub="finops-anomaly-sub", service="Amazon EC2", impact=5.0, start="2026-12-01T00:00:00Z"):
    return {"record_type": "anomaly", "anomaly_id": aid, "sns_timestamp": ts, "subscription_name": sub,
            "service": service, "region": SG, "impact_usd": impact, "max_daily_impact_usd": impact / 2,
            "anomaly_start_date": start, "anomaly_end_date": None}


# ------------------------------------------------------------- costs ----

def test_cost_request_is_90_days_daily_by_service_usage_only():
    req = app.cost_request(dt.date(2026, 12, 8))
    assert req["TimePeriod"] == {"Start": "2026-09-09", "End": "2026-12-08"}       # End exclusive
    assert req["Granularity"] == "DAILY" and req["Metrics"] == ["UnblendedCost"]
    assert req["GroupBy"] == [{"Type": "DIMENSION", "Key": "SERVICE"}]
    assert req["Filter"] == {"Dimensions": {"Key": "RECORD_TYPE", "Values": ["Usage"]}}


def test_fetch_costs_follows_pages_and_drops_response_metadata():
    ce = FakeCE([{"ResultsByTime": [], "NextPageToken": "p2"}, {"ResultsByTime": []}])
    pages = app.fetch_costs(ce, {"Granularity": "DAILY"})
    assert len(pages) == 2 and all("ResponseMetadata" not in p for p in pages)
    assert "NextPageToken" not in ce.calls[0] and ce.calls[1]["NextPageToken"] == "p2"


def test_spend_series_keeps_top_services_and_groups_the_rest():
    amounts = {f"Svc{i:02d}": 10 - i for i in range(10)}             # Svc00 largest ... Svc09 smallest
    pages = [{"ResultsByTime": [day_result("2026-12-01", amounts), day_result("2026-12-02", {"Svc00": 1})]}]
    sp = app.spend_series(pages)
    names = [s["name"] for s in sp["services"]]
    assert names == [f"Svc{i:02d}" for i in range(8)] + ["Other"]
    assert sp["services"][-1]["total_usd"] == 3.0                    # Svc08 2 + Svc09 1
    assert sp["services"][0]["values"] == [10.0, 1.0]
    assert sp["dates"] == ["2026-12-01", "2026-12-02"]
    assert sp["daily_total"] == [55.0, 1.0] and sp["period_total_usd"] == 56.0


def test_spend_totals_for_last_7_and_30_days():
    days = [(dt.date(2026, 11, 1) + dt.timedelta(days=i)).isoformat() for i in range(40)]
    sp = app.spend_series([{"ResultsByTime": [day_result(d, {"S": 1.0}) for d in days]}])
    assert (sp["last_7_days_usd"], sp["last_30_days_usd"], sp["period_total_usd"]) == (7.0, 30.0, 40.0)


def test_spend_with_no_groups_counts_the_day_as_zero():
    sp = app.spend_series([{"ResultsByTime": [day_result("2026-12-01", {})]}])
    assert sp["dates"] == ["2026-12-01"] and sp["daily_total"] == [0.0] and sp["services"] == []


# ---------------------------------------------------------- findings ----

def test_findings_open_removed_excluded_and_counts(infra):
    put(infra, arn("volume", "vol-1"), c.WASTE_EBS_UNATTACHED, c.DETECTED, est_daily_cost_usd=0.003156)
    put(infra, arn("volume", "vol-2"), c.WASTE_EBS_UNATTACHED, c.PENDING_APPROVAL, est_daily_cost_usd=0.003156)
    put(infra, arn("instance", "i-1"), c.WASTE_UNTAGGED, c.DETECTED, est_daily_cost_usd=0,
        untagged_daily_cost_usd=0.3168)                              # the resource's own cost
    put(infra, arn("instance", "i-2"), c.WASTE_EC2_IDLE, c.REMEDIATED, est_daily_cost_usd=0.3168,
        est_monthly_saving_usd=9.636, remediated_at="2026-12-01T03:15:00Z")
    put(infra, arn("instance", "i-2"), c.WASTE_UNTAGGED, c.REMEDIATED, est_monthly_saving_usd=0,
        remediated_at="2026-12-01T03:15:00Z")                        # tagging saves nothing (Section 10)
    put(infra, arn("volume", "vol-x"), c.WASTE_EBS_UNATTACHED, c.EXCLUDED, est_daily_cost_usd=0.003156)
    put(infra, arn("volume", "vol-r"), c.WASTE_EBS_UNATTACHED, c.RESOLVED)
    records = {s: infra.store.query_status(s) for s in app.ALL_STATUSES}
    f = app.summarise_findings(records)
    rows = {r["waste_type"]: r for r in f["waste_by_category"]}
    assert rows["ebs-unattached"]["open_count"] == 2 and rows["ebs-unattached"]["open_monthly_usd"] == 0.19
    assert rows["untagged"]["open_count"] == 1 and rows["untagged"]["open_monthly_usd"] == 9.64
    assert rows["ec2-idle"]["removed_count"] == 1 and rows["ec2-idle"]["removed_monthly_usd"] == 9.64
    assert rows["untagged"]["removed_count"] == 1 and rows["untagged"]["removed_monthly_usd"] == 0.0
    assert rows["ebs-unattached"]["excluded_count"] == 1                      # history, not open (issue 11)
    assert f["open"] == {"count": 3, "monthly_usd": 9.83}
    assert f["removed"] == {"count": 2, "monthly_usd": 9.64}
    assert f["excluded"] == {"count": 1, "monthly_usd": 0.1}
    assert f["counts"]["RESOLVED"] == 1 and f["counts"]["DETECTED"] == 2 and f["counts"]["PENDING_APPROVAL"] == 1
    assert set(f["counts"]) == set(c.STATUSES)


def test_cumulative_savings_by_remediated_day(infra):
    for i, (day, amount) in enumerate([("2026-11-27T10:00:00Z", 0.046), ("2026-11-27T12:00:00Z", 3.65),
                                       ("2026-11-28T01:00:00Z", 19.11)]):
        put(infra, arn("volume", f"vol-{i}"), c.WASTE_EBS_UNATTACHED, c.REMEDIATED,
            est_monthly_saving_usd=amount, remediated_at=day)
    f = app.summarise_findings({c.REMEDIATED: infra.store.query_status(c.REMEDIATED)})
    assert f["savings"]["dates"] == ["2026-11-27", "2026-11-28"]
    assert f["savings"]["cumulative_monthly_usd"] == [3.7, 22.81]
    assert f["savings"]["total_monthly_usd"] == 22.81


def test_empty_table_gives_zeros():
    f = app.summarise_findings({})
    assert f["open"] == {"count": 0, "monthly_usd": 0.0} and f["savings"]["dates"] == []
    assert [r["waste_type"] for r in f["waste_by_category"]] == list(app.WASTE_ORDER)


# --------------------------------------------------------- anomalies ----

def test_anomalies_grouped_by_id_sample_left_out_unparsed_counted(infra):
    p = "anomalies/year=2026/month=12/day=01/"
    put_json(infra, p + "anomaly-20261201T010000Z-a1-m1.json", anomaly("a1", "2026-12-01T01:00:00.000Z", impact=2))
    put_json(infra, p + "anomaly-20261202T010000Z-a1-m2.json", anomaly("a1", "2026-12-02T01:00:00.000Z", impact=6))
    put_json(infra, p + "anomaly-20261202T020000Z-a2-m3.json", anomaly("a2", "2026-12-02T02:00:00.000Z",
                                                                         start="2026-11-30T00:00:00Z"))
    put_json(infra, p + "anomaly-20261127T202409Z-finops-test-m3-0001-m4.json",
             anomaly("finops-test-m3-0001", "2026-11-27T20:24:09.000Z", sub="finops-m3-sample"))
    put_json(infra, p + "unparsed-20261203T010000Z-m5.json", {"record_type": "anomaly-unparsed"})
    an = app.summarise_anomalies(infra.s3, REPORTS, infra.log)
    assert an["count"] == 2 and an["unparsed"] == 1 and an["samples_excluded"] == 1 and not an["truncated"]
    a1 = next(a for a in an["items"] if a["anomaly_id"] == "a1")
    assert a1["alerts"] == 2 and a1["impact_usd"] == 6                       # latest record of a1
    assert [a["anomaly_id"] for a in an["items"]] == ["a2", "a1"]            # by start date
    assert all(a["anomaly_id"] != "finops-test-m3-0001" for a in an["items"])


def test_anomaly_reading_is_capped_at_the_newest_keys(infra, monkeypatch):
    monkeypatch.setattr(app, "ANOMALY_KEY_LIMIT", 2)
    for i in range(3):
        put_json(infra, f"anomalies/year=2026/month=12/day=0{i + 1}/anomaly-2026120{i + 1}T000000Z-a{i}-m.json",
                 anomaly(f"a{i}", f"2026-12-0{i + 1}T00:00:00.000Z"))
    an = app.summarise_anomalies(infra.s3, REPORTS, infra.log)
    assert an["truncated"] and {a["anomaly_id"] for a in an["items"]} == {"a1", "a2"}


# ---------------------------------------------------------- recovery ----

def test_recovery_is_na_without_an_estate():
    r = app.recovery({}, None, None)
    assert not r["available"] and r["rate_pct"] is None and r["reason"] == "no scenario estate recorded"


@pytest.mark.parametrize("estate, reason", [
    ({"total_monthly_usd": 10}, "scenario estate file unreadable"),
    ({"created_at": "yesterday", "total_monthly_usd": 10}, "scenario estate file unreadable"),
    ({"created_at": "2026-12-01T00:00:00Z", "total_monthly_usd": 0}, "scenario estate has no cost"),
])
def test_recovery_is_na_for_an_unusable_estate(estate, reason):
    r = app.recovery({}, "costs/estate/x.json", estate)
    assert not r["available"] and r["reason"] == reason


def test_recovery_rate_counts_only_savings_since_the_estate(infra):
    start = "2026-12-01T00:00:00Z"
    put(infra, arn("volume", "vol-old"), c.WASTE_EBS_UNATTACHED, c.REMEDIATED,
        est_monthly_saving_usd=5.0, remediated_at="2026-11-28T00:00:00Z")    # earlier session
    put(infra, arn("instance", "i-s1"), c.WASTE_EC2_IDLE, c.REMEDIATED,
        est_monthly_saving_usd=9.636, remediated_at="2026-12-01T05:00:00Z")
    put(infra, arn("volume", "vol-s2"), c.WASTE_EBS_UNATTACHED, c.REMEDIATED,
        est_monthly_saving_usd=0.046, remediated_at="2026-12-01T06:00:00Z")
    put(infra, arn("volume", "vol-s7"), c.WASTE_EBS_UNATTACHED, c.EXCLUDED, est_daily_cost_usd=0.003156,
        first_seen="2026-12-01T01:00:00Z")                                  # detected, not removed
    put(infra, arn("volume", "vol-gone"), c.WASTE_EBS_UNATTACHED, c.EXCLUDED, est_daily_cost_usd=0.003156,
        first_seen="2026-11-23T01:00:00Z")                                  # earlier session: left out
    records = {s: infra.store.query_status(s) for s in app.ALL_STATUSES}
    r = app.recovery(records, "costs/estate/estate-20261201T000000Z.json",
                     {"created_at": start, "total_monthly_usd": 40.0})
    assert r["available"] and r["removed_monthly_usd"] == 9.68 and r["rate_pct"] == 24.2
    assert r["not_removed_monthly_usd"] == 0.1 and r["not_removed_pct"] == 0.2
    assert r["estate_monthly_usd"] == 40.0 and r["estate_created_at"] == start


def test_newest_estate_file_is_used(infra):
    put_json(infra, "costs/estate/estate-20261124T000000Z.json", {"created_at": "2026-11-24T00:00:00Z",
                                                                   "total_monthly_usd": 1})
    put_json(infra, "costs/estate/estate-20261201T000000Z.json", {"created_at": "2026-12-01T00:00:00Z",
                                                                   "total_monthly_usd": 2})
    key, estate = app.newest_estate(infra.s3, REPORTS)
    assert key.endswith("20261201T000000Z.json") and estate["total_monthly_usd"] == 2
    assert app.newest_estate(boto3.client("s3", region_name=SG), REPORTS)[0] == key


# --------------------------------------------------------------- run ----

def full_setup(infra):
    put(infra, arn("volume", "vol-1"), c.WASTE_EBS_UNATTACHED, c.DETECTED, est_daily_cost_usd=0.003156)
    put(infra, arn("instance", "i-2"), c.WASTE_EC2_IDLE, c.REMEDIATED, est_monthly_saving_usd=9.636,
        remediated_at="2026-12-01T03:15:00Z")
    put_json(infra, "anomalies/year=2026/month=12/day=01/anomaly-20261201T010000Z-a1-m1.json",
             anomaly("a1", "2026-12-01T01:00:00.000Z"))
    put_json(infra, "costs/estate/estate-20261201T000000Z.json",
             {"created_at": "2026-12-01T00:00:00Z", "total_monthly_usd": 20.0})
    return FakeCE([{"ResultsByTime": [day_result("2026-12-06", {"Amazon EC2": 0.5, "AWS Config": 0.02})]}])


def test_run_writes_costs_data_json_then_one_email(infra):
    ce = full_setup(infra)
    out = reporter(infra, ce=ce).run()
    [costs_key] = keys(infra, "costs/year=")
    assert costs_key == "costs/year=2026/month=12/day=07/ce-20261207T180000Z-rep1.json"
    saved = json.loads(infra.s3.get_object(Bucket=REPORTS, Key=costs_key)["Body"].read())
    assert saved["request"] == ce.calls[0] and len(saved["pages"]) == 1
    obj, data = data_json(infra)
    assert obj["ContentType"] == "application/json" and obj["CacheControl"] == "no-store"
    assert data["schema_version"] == 1 and data["generated_at"] == "2026-12-07T18:00:00Z"
    assert (data["mode"], data["safety_profile"], data["profile"]) == ("ACTIVE", "LAB", "TEST")
    assert data["price_table_date"] == "2026-11-22" and data["dashboard_url"] == URL
    assert data["recovery"]["rate_pct"] == 48.2 and data["anomalies"]["count"] == 1
    assert out["open"] == {"count": 1, "monthly_usd": 0.1} and out["recovery_pct"] == 48.2
    assert len(emails(infra)) == 1


def test_email_figures_are_the_data_json_figures(infra):
    reporter(infra, ce=full_setup(infra)).run()
    _, data = data_json(infra)
    [mail] = emails(infra)
    body = mail["Message"]
    assert mail["Subject"] == "[finops] Weekly summary - 2026-12-07"
    assert f"Last 7 days:   USD {data['spend']['last_7_days_usd']:.2f}" in body
    assert f"Last 30 days:  USD {data['spend']['last_30_days_usd']:.2f}" in body
    assert f"Waste still open: {data['open']['count']} finding(s), est. USD {data['open']['monthly_usd']:.2f}" in body
    assert f"Waste removed:    {data['removed']['count']} finding(s), est. saving USD " \
           f"{data['removed']['monthly_usd']:.2f}" in body
    assert f"Recovery rate: {data['recovery']['rate_pct']:.1f}%" in body
    assert f"Cost anomalies: {data['anomalies']['count']} distinct" in body
    assert f"Dashboard: {URL}" in body and "run rep1" in body


def test_email_without_dashboard_or_estate(infra):
    infra.env.dashboard_url = "none"
    reporter(infra).run()
    body = emails(infra)[0]["Message"]
    assert "Dashboard: not deployed in this region" in body
    assert "Recovery rate: n/a (no scenario estate recorded)" in body


def test_cost_explorer_failure_writes_nothing_and_sends_nothing(infra):
    ce = FakeCE(error=RuntimeError("AccessDeniedException"))
    with pytest.raises(RuntimeError):
        reporter(infra, ce=ce).run()
    assert keys(infra, "") == [] and emails(infra) == []


def test_email_failure_still_leaves_data_json_and_fails_the_run(infra, monkeypatch):
    def boom(**_kw):
        raise RuntimeError("SNS down")
    monkeypatch.setattr(infra.sns, "publish", boom)
    with pytest.raises(RuntimeError):
        reporter(infra).run()
    assert keys(infra, "dashboard/") == ["dashboard/data.json"]


def test_data_json_failure_sends_no_email(infra, monkeypatch):
    real = infra.s3.put_object

    def put_object(**kw):
        if kw["Key"] == app.DATA_KEY:
            raise RuntimeError("S3 down")
        return real(**kw)
    monkeypatch.setattr(infra.s3, "put_object", put_object)
    with pytest.raises(RuntimeError):
        reporter(infra).run()
    assert emails(infra) == []


def test_env_defaults_dashboard_url_to_none():
    env = app.Env({"REPORTS_BUCKET": "b", "ALERTS_TOPIC_ARN": "t", "STATE_TABLE_NAME": "s"})
    assert env.dashboard_url == "none"


def test_handler_reads_its_environment(infra, monkeypatch):
    for k, v in {"REPORTS_BUCKET": REPORTS, "ALERTS_TOPIC_ARN": infra.env.alerts_topic_arn,
                 "STATE_TABLE_NAME": infra.table.name, "DASHBOARD_URL": URL, "PROFILE": "TEST",
                 "MODE": "DRY_RUN", "SAFETY_PROFILE": "LAB"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(app.boto3, "client", lambda name, **kw: FakeCE() if name == "ce"
                        else boto3.session.Session().client(name, region_name=SG))
    out = app.handler({"source": "schedule"}, SimpleNamespace(aws_request_id="req-123456789"))
    assert out["component"] == "reporter"
    assert data_json(infra)[1]["mode"] == "DRY_RUN"


# ---------------------------------------------------------- template ----

def test_template_function_schedule_alarm_and_log_group():
    fn = framework_resource("ReporterFunction")["Properties"]
    assert fn["FunctionName"] == "finops-reporter" and fn["CodeUri"] == "src/reporter/"
    assert (fn["MemorySize"], fn["Timeout"]) == (256, 120)
    assert fn["EventInvokeConfig"]["MaximumRetryAttempts"] == 0
    env = fn["Environment"]["Variables"]
    assert {"MODE", "SAFETY_PROFILE", "ALLOW_AUTO_DESTRUCTIVE", "ALERTS_TOPIC_ARN", "REPORTS_BUCKET",
            "DASHBOARD_URL"} <= set(env)
    assert "DashboardUrl" in json.dumps(env["DASHBOARD_URL"])
    lg = framework_resource("ReporterLogGroup")["Properties"]
    assert lg == {"LogGroupName": "/aws/lambda/finops-reporter", "RetentionInDays": 30}
    sch = framework_resource("ReportSchedule")["Properties"]
    assert sch["Name"] == "finops-report" and sch["ScheduleExpression"] == "cron(0 2 ? * MON *)"
    assert sch["ScheduleExpressionTimezone"] == "Asia/Kuala_Lumpur" and sch["State"] == "ENABLED"
    assert json.loads(sch["Target"]["Input"]) == {"source": "schedule"}
    alarm = framework_resource("ReporterErrorsAlarm")["Properties"]
    assert alarm["AlarmName"] == "finops-reporter-errors" and alarm["Threshold"] == 0


def test_template_reporter_role_reads_only_anomalies_and_estate():
    stmts = {s["Sid"]: s for s in
             framework_resource("ReporterRole")["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]}
    assert stmts["ListAnomaliesAndEstate"]["Action"] == "s3:ListBucket"
    assert stmts["ListAnomaliesAndEstate"]["Condition"] == {"StringLike": {"s3:prefix": ["anomalies/*",
                                                                                         "costs/estate/*"]}}
    read = json.dumps(stmts["ReadAnomaliesAndEstate"]["Resource"])
    assert "/anomalies/*" in read and "/costs/estate/*" in read and "findings" not in read
    assert stmts["OwnLogGroup"]["Resource"] == "ReporterLogGroup.Arn"              # D4 closed
    actions = json.dumps([s["Action"] for s in stmts.values()])
    assert "ec2:" not in actions and "rds:" not in actions and "s3:Delete" not in actions


def test_template_scheduler_role_may_invoke_the_reporter():
    stmt = framework_resource("SchedulerRole")["Properties"]["Policies"][0]["PolicyDocument"]["Statement"][0]
    assert "ReporterFunction.Arn" in stmt["Resource"] and len(stmt["Resource"]) == 7
