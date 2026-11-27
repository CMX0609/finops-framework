"""finops-anomaly-processor, Step 3.7 (Plan 6.0_Final Phase 3 unit tests, pytest + moto)."""
import copy
import datetime as dt
import json
from pathlib import Path
from types import SimpleNamespace

import boto3
import pytest
from botocore.exceptions import ClientError

from anomaly_processor import app
from conftest import framework_resource

SG = "ap-southeast-1"
REPORTS = "finops-reports-test"
RAW_TOPIC = "arn:aws:sns:ap-southeast-1:123456789012:finops-anomaly-raw"
NOW = dt.datetime(2026, 11, 28, 3, 5, 0, tzinfo=dt.timezone.utc)
TS = "2026-11-28T03:04:05.123Z"
MID = "0f6a2a4e-5b1c-5d7e-9f80-1a2b3c4d5e6f"
REPO = Path(__file__).resolve().parent.parent

# The example on AWS's "Getting started with AWS Cost Anomaly Detection" page,
# with its two trailing commas removed so it is valid JSON. Field names verbatim.
AWS_EXAMPLE = {
    "accountId": "123456789012",
    "anomalyDetailsLink": "https://console.aws.amazon.com/cost-management/home#/anomaly-detection/monitors/abcdef12-1234-4ea0-84cc-918a97d736ef/anomalies/12345678-abcd-ef12-3456-987654321a12",
    "anomalyEndDate": "2021-05-25T00:00:00Z",
    "anomalyId": "12345678-abcd-ef12-3456-987654321a12",
    "anomalyScore": {"currentScore": 0.47, "maxScore": 0.47},
    "anomalyStartDate": "2021-05-25T00:00:00Z",
    "dimensionKey": {"type": "DIMENSION", "key": "SERVICE"},
    "dimensionalValue": "ServiceName",
    "impact": {"maxImpact": 151, "totalActualSpend": 1301, "totalExpectedSpend": 300,
               "totalImpact": 1001, "totalImpactPercentage": 333.67},
    "monitorArn": "arn:aws:ce::123456789012:anomalymonitor/abcdef12-1234-4ea0-84cc-918a97d736ef",
    "rootCauses": [{
        "linkedAccount": "AnomalousLinkedAccount",
        "linkedAccountName": "AnomalousLinkedAccountName",
        "region": "AnomalousRegionName",
        "service": "AnomalousServiceName",
        "usageType": "AnomalousUsageType",
        "impact": {"contribution": 601},
    }],
    "subscriptionId": "874c100c-59a6-4abb-a10a-4682cc3f2d69",
    "subscriptionName": "alertSubscription",
}


def example(**changes):
    msg = copy.deepcopy(AWS_EXAMPLE)
    for k, v in changes.items():
        if v is None:
            msg.pop(k, None)
        else:
            msg[k] = v
    return msg


def sns_record(message, message_id=MID, ts=TS, subject=None):
    return {
        "EventSource": "aws:sns", "EventVersion": "1.0",
        "EventSubscriptionArn": f"{RAW_TOPIC}:sub-1",
        "Sns": {
            "Type": "Notification", "MessageId": message_id, "TopicArn": RAW_TOPIC,
            "Subject": subject, "Timestamp": ts, "SignatureVersion": "1",
            "Message": message if isinstance(message, str) or message is None else json.dumps(message),
        },
    }


def event(*records):
    return {"Records": list(records)}


@pytest.fixture
def infra(aws):
    """Alerts topic with an SQS queue subscribed (to read the emails), and a versioned reports bucket."""
    sns = boto3.client("sns", region_name=SG)
    sqs = boto3.client("sqs", region_name=SG)
    s3 = boto3.client("s3", region_name=SG)
    topic = sns.create_topic(Name="finops-alerts")["TopicArn"]
    q_url = sqs.create_queue(QueueName="alerts")["QueueUrl"]
    q_arn = sqs.get_queue_attributes(QueueUrl=q_url, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
    sns.subscribe(TopicArn=topic, Protocol="sqs", Endpoint=q_arn)
    s3.create_bucket(Bucket=REPORTS, CreateBucketConfiguration={"LocationConstraint": SG})
    s3.put_bucket_versioning(Bucket=REPORTS, VersioningConfiguration={"Status": "Enabled"})
    env = app.Env({"ALERTS_TOPIC_ARN": topic, "REPORTS_BUCKET": REPORTS})
    return SimpleNamespace(sns=sns, sqs=sqs, s3=s3, topic=topic, q_url=q_url, env=env)


def processor(infra, log, env=None, sns=None, now=NOW):
    return app.Processor(env or infra.env, log, sns=sns or infra.sns, s3=infra.s3, now=now)


def emails(infra):
    msgs = infra.sqs.receive_message(QueueUrl=infra.q_url, MaxNumberOfMessages=10).get("Messages", [])
    return [json.loads(m["Body"]) for m in msgs]


def keys(infra, prefix="anomalies/"):
    resp = infra.s3.list_objects_v2(Bucket=REPORTS, Prefix=prefix)
    return sorted(o["Key"] for o in resp.get("Contents", []))


def stored(infra, key):
    body = infra.s3.get_object(Bucket=REPORTS, Key=key)["Body"].read().decode()
    assert body.endswith("\n") and body.count("\n") == 1     # one JSON object on one line
    return json.loads(body)


# ------------------------------------------------------- field mapping ----

def test_documented_example_maps_every_field(infra, log):
    out = processor(infra, log).handle(event(sns_record(AWS_EXAMPLE)))
    key = (f"anomalies/year=2026/month=11/day=28/anomaly-20261128T030405Z-"
           f"12345678-abcd-ef12-3456-987654321a12-{MID}.json")
    assert out["processed"] == 1 and out["keys"] == [key] and keys(infra) == [key]
    rec = stored(infra, key)
    assert rec["record_type"] == "anomaly" and rec["schema_version"] == 1
    assert rec["service"] == "AnomalousServiceName"
    assert rec["region"] == "AnomalousRegionName"
    assert rec["root_cause"] == ("AnomalousServiceName in AnomalousRegionName, usage type AnomalousUsageType, "
                                 "account AnomalousLinkedAccount (AnomalousLinkedAccountName)")
    assert rec["impact_usd"] == 1001 and rec["actual_spend_usd"] == 1301
    assert rec["expected_spend_usd"] == 300 and rec["impact_pct"] == 333.67
    assert rec["max_daily_impact_usd"] == 151
    assert rec["root_causes"] == [{
        "service": "AnomalousServiceName", "region": "AnomalousRegionName",
        "usage_type": "AnomalousUsageType", "linked_account": "AnomalousLinkedAccount",
        "linked_account_name": "AnomalousLinkedAccountName", "contribution_usd": 601}]
    assert rec["anomaly_id"] == AWS_EXAMPLE["anomalyId"]
    assert rec["account_id"] == "123456789012"
    assert rec["monitor_arn"] == AWS_EXAMPLE["monitorArn"]
    assert rec["subscription_name"] == "alertSubscription"
    assert rec["subscription_id"] == AWS_EXAMPLE["subscriptionId"]
    assert rec["anomaly_start_date"] == rec["anomaly_end_date"] == "2021-05-25T00:00:00Z"
    assert rec["dimension_key"] == "SERVICE" and rec["dimensional_value"] == "ServiceName"
    assert rec["score_current"] == rec["score_max"] == 0.47
    assert rec["details_link"] == AWS_EXAMPLE["anomalyDetailsLink"]
    assert rec["sns_message_id"] == MID and rec["sns_timestamp"] == "2026-11-28T03:04:05Z"
    assert rec["sns_topic_arn"] == RAW_TOPIC and rec["processed_at"] == "2026-11-28T03:05:00Z"
    assert rec["warnings"] == []


def test_alert_email_subject_and_body(infra, log):
    out = processor(infra, log).handle(event(sns_record(AWS_EXAMPLE)))
    (mail,) = emails(infra)
    assert mail["Subject"] == ("[finops] Cost anomaly: USD 1,001.00 above expected - "
                               "AnomalousServiceName (AnomalousRegionName)")
    body = mail["Message"]
    for text in ("Service:       AnomalousServiceName",
                 "Region:        AnomalousRegionName",
                 "Root cause:    AnomalousServiceName in AnomalousRegionName, usage type AnomalousUsageType",
                 "Dollar impact: USD 1,001.00 (actual 1,301.00, expected 300.00, +333.67%)",
                 "Largest daily impact: USD 151.00",
                 "Period:        2021-05-25T00:00:00Z to 2021-05-25T00:00:00Z",
                 "Score:         0.47 (max 0.47)",
                 f"Anomaly ID:    {AWS_EXAMPLE['anomalyId']}",
                 f"AWS console:   {AWS_EXAMPLE['anomalyDetailsLink']}",
                 f"Stored at:     s3://{REPORTS}/{out['keys'][0]}",
                 "The framework takes no action on anomalies"):
        assert text in body
    assert "Fields AWS did not send as expected" not in body


def test_root_causes_sorted_largest_contribution_first(infra, log):
    causes = [
        {"service": "AWS Lambda", "region": "us-east-1", "usageType": "Request", "impact": {"contribution": 1.5}},
        {"service": "Amazon EC2", "region": "ap-southeast-1", "usageType": "BoxUsage", "impact": {"contribution": 9.1}},
        {"service": "Amazon S3", "region": "ap-southeast-1"},
        {"service": "Amazon RDS", "region": "us-east-1", "impact": {"contribution": "3.25"}},
    ]
    out = processor(infra, log).handle(event(sns_record(example(rootCauses=causes))))
    rec = stored(infra, out["keys"][0])
    assert [c["service"] for c in rec["root_causes"]] == ["Amazon EC2", "Amazon RDS", "AWS Lambda", "Amazon S3"]
    assert rec["service"] == "Amazon EC2" and rec["region"] == "ap-southeast-1"
    assert rec["usage_type"] == "BoxUsage"
    assert rec["root_causes"][1]["contribution_usd"] == 3.25
    assert rec["warnings"] == []           # a missing contribution is allowed
    body = emails(infra)[0]["Message"]
    assert "  1. Amazon EC2 in ap-southeast-1, usage type BoxUsage: USD 9.10" in body
    assert "  4. Amazon S3 in ap-southeast-1: unknown" in body


@pytest.mark.parametrize("causes, warning", [
    ([], None),
    (None, "missing: rootCauses"),
    ("Amazon EC2", "not a list: rootCauses"),
    (["Amazon EC2"], "not an object: rootCauses[0]"),
])
def test_no_root_causes_falls_back_to_dimensional_value(infra, log, causes, warning):
    msg = example(dimensionalValue="Amazon Elastic Compute Cloud - Compute")
    if causes is None:
        msg.pop("rootCauses")
    else:
        msg["rootCauses"] = causes
    out = processor(infra, log).handle(event(sns_record(msg)))
    rec = stored(infra, out["keys"][0])
    assert rec["service"] == "Amazon Elastic Compute Cloud - Compute"
    assert rec["region"] == "unknown"
    assert rec["root_cause"] == "not given by AWS"
    assert rec["root_causes"] == []
    assert "service taken from dimensionalValue (no root-cause service)" in rec["warnings"]
    if warning:
        assert warning in rec["warnings"]
    (mail,) = emails(infra)
    # 101 characters in full, so the service name is shortened and "(unknown)" kept
    assert mail["Subject"] == ("[finops] Cost anomaly: USD 1,001.00 above expected - "
                               "Amazon Elastic Compute Cloud - Co… (unknown)")
    assert len(mail["Subject"].encode("utf-8")) == 99
    assert "Fields AWS did not send as expected" in mail["Message"]


def test_dimensional_value_not_used_for_a_non_service_monitor(infra, log):
    msg = example(rootCauses=[], dimensionKey={"type": "DIMENSION", "key": "LINKED_ACCOUNT"},
                  dimensionalValue="111122223333")
    out = processor(infra, log).handle(event(sns_record(msg)))
    rec = stored(infra, out["keys"][0])
    assert rec["service"] == "unknown" and rec["region"] == "unknown"


def test_missing_impact_is_unknown_and_still_alerted(infra, log):
    out = processor(infra, log).handle(event(sns_record(example(impact=None))))
    rec = stored(infra, out["keys"][0])
    assert rec["impact_usd"] is None and rec["actual_spend_usd"] is None
    assert "missing: impact" in rec["warnings"]
    assert "missing: impact.totalImpact" in rec["warnings"]
    (mail,) = emails(infra)
    assert mail["Subject"].startswith("[finops] Cost anomaly: unknown amount above expected - ")
    assert "Dollar impact: unknown" in mail["Message"]


def test_numbers_as_strings_are_read_and_bad_numbers_become_null(infra, log):
    impact = {"maxImpact": "2.5", "totalActualSpend": "3", "totalExpectedSpend": "x",
              "totalImpact": "2.75", "totalImpactPercentage": True}
    out = processor(infra, log).handle(event(sns_record(example(impact=impact,
                                                                anomalyScore={"currentScore": "NaN"}))))
    rec = stored(infra, out["keys"][0])
    assert rec["impact_usd"] == 2.75 and rec["max_daily_impact_usd"] == 2.5 and rec["actual_spend_usd"] == 3
    assert rec["expected_spend_usd"] is None and rec["impact_pct"] is None and rec["score_current"] is None
    for w in ("not a number: impact.totalExpectedSpend", "not a number: impact.totalImpactPercentage",
              "not a number: anomalyScore.currentScore", "missing: anomalyScore.maxScore"):
        assert w in rec["warnings"]
    assert "Dollar impact: USD 2.75 (actual 3.00)" in emails(infra)[0]["Message"]


def test_negative_impact_says_below_expected(infra, log):
    msg = example(impact={**AWS_EXAMPLE["impact"], "totalImpact": -4.5})
    processor(infra, log).handle(event(sns_record(msg)))
    assert "USD 4.50 below expected" in emails(infra)[0]["Subject"]


def test_long_service_name_is_shortened_and_region_kept(infra, log):
    causes = [{"service": "S" * 150, "region": "ap-southeast-1", "impact": {"contribution": 1}}]
    processor(infra, log).handle(event(sns_record(example(rootCauses=causes))))
    subject = emails(infra)[0]["Subject"]
    assert subject.startswith("[finops] Cost anomaly: USD 1,001.00 above expected - SSS")
    assert subject.endswith("S… (ap-southeast-1)")
    assert len(subject.encode("utf-8")) == 99           # SNS: "less than 100 characters"
    assert stored(infra, keys(infra)[0])["service"] == "S" * 150   # full name kept in the record


def test_long_region_text_is_shortened_and_still_closes_the_bracket(infra, log):
    causes = [{"service": "Amazon EC2", "region": "R" * 80, "impact": {"contribution": 1}}]
    processor(infra, log).handle(event(sns_record(example(rootCauses=causes))))
    subject = emails(infra)[0]["Subject"]
    assert subject.endswith(" (" + "R" * 27 + "…)")
    assert "- Amazon EC2 (" in subject and len(subject.encode("utf-8")) <= 99


@pytest.mark.parametrize("service, region", [
    ("Amazon EC2", "us-east-1"),
    ("Amazon Elastic Compute Cloud - Compute", "ap-southeast-1"),
    ("É" * 120, "eu-west-3"),            # 2-byte characters: the byte limit still holds
])
@pytest.mark.parametrize("impact", [1001, -4.5, None, 1234567890.12])
def test_subject_always_fits_and_ends_with_the_region(service, region, impact):
    rec = {"impact_usd": impact, "service": service, "region": region}
    subject = app.anomaly_subject(rec)
    assert len(subject.encode("utf-8")) <= 99
    assert subject.endswith(f" ({region})")
    assert subject.startswith("[finops] Cost anomaly: ")


@pytest.mark.parametrize("text, max_bytes, expected", [
    ("Amazon EC2", 20, "Amazon EC2"),                 # fits: unchanged
    ("Amazon EC2", 10, "Amazon EC2"),                 # exactly fits
    ("Amazon EC2", 9, "Amazon…"),               # cut; trailing space dropped before "…"
    ("Amazon Elastic Compute Cloud - Compute", 33, "Amazon Elastic Compute Cloud…"),  # no dangling " -"
    ("Amazon EC2", 3, "…"),
    ("Amazon EC2", 2, ""),                            # no room even for "…"
])
def test_shorten(text, max_bytes, expected):
    assert app.shorten(text, max_bytes) == expected


def test_raw_message_is_stored_exactly(infra, log):
    raw = json.dumps(AWS_EXAMPLE, indent=4)
    out = processor(infra, log).handle(event(sns_record(raw, subject="AWS Cost Anomaly Detection alert")))
    rec = stored(infra, out["keys"][0])
    assert rec["raw_message"] == raw
    assert rec["sns_subject"] == "AWS Cost Anomaly Detection alert"


# ---------------------------------------------------- malformed input ----

AWS_PAGE_TEXT = json.dumps(AWS_EXAMPLE).replace('"contribution": 601}', '"contribution": 601,}')


@pytest.mark.parametrize("message, reason", [
    ("this is not json", "not JSON (JSONDecodeError)"),
    (AWS_PAGE_TEXT, "not JSON (JSONDecodeError)"),        # the docs' trailing comma: parser stays strict
    (None, "not JSON (TypeError)"),
    ("[1, 2, 3]", "not a JSON object (list)"),
    ('"text"', "not a JSON object (str)"),
    ('{"impact": {"totalImpact": 5}}', "no anomalyId"),
    ('{"anomalyId": "   "}', "no anomalyId"),
])
def test_unreadable_message_is_stored_and_reported_without_raising(infra, log, message, reason):
    out = processor(infra, log).handle(event(sns_record(message)))
    key = f"anomalies/year=2026/month=11/day=28/unparsed-20261128T030405Z-{MID}.json"
    assert out == {"component": "anomaly-processor", "processed": 0, "unparsed": 1, "ignored": 0,
                   "keys": [key]}
    rec = stored(infra, key)
    assert rec["record_type"] == "anomaly-unparsed" and rec["reason"] == reason
    assert rec["raw_message"] == message and rec["sns_message_id"] == MID
    (mail,) = emails(infra)
    assert mail["Subject"] == "[finops] Unreadable cost anomaly message"
    assert f"Reason:        {reason}" in mail["Message"]
    assert f"Stored at:     s3://{REPORTS}/{key}" in mail["Message"]


def test_unreadable_message_email_quotes_only_the_first_1000_characters(infra, log):
    raw = "x" * 5000
    processor(infra, log).handle(event(sns_record(raw)))
    body = emails(infra)[0]["Message"]
    assert "x" * 1000 + " [...]" in body and "x" * 1001 not in body
    assert stored(infra, keys(infra)[0])["raw_message"] == raw     # full text kept in S3


@pytest.mark.parametrize("evt", [
    {}, {"source": "schedule"}, {"Records": []}, {"Records": [{"EventSource": "aws:sqs", "body": "{}"}]},
    None, [],
])
def test_event_not_from_sns_is_ignored(infra, log, evt):
    out = processor(infra, log).handle(evt)
    assert out["processed"] == 0 and out["unparsed"] == 0 and out["ignored"] == 1
    assert keys(infra) == [] and emails(infra) == []


# --------------------------------------------------- failures and retries ----

def test_s3_failure_raises_and_sends_no_email(infra, log):
    env = app.Env({"ALERTS_TOPIC_ARN": infra.topic, "REPORTS_BUCKET": "no-such-bucket"})
    with pytest.raises(ClientError):
        processor(infra, log, env=env).handle(event(sns_record(AWS_EXAMPLE)))
    assert emails(infra) == []


class FailingSns:
    def publish(self, **_kwargs):
        raise RuntimeError("SNS unavailable")


def test_publish_failure_raises_and_the_retry_overwrites_the_same_key(infra, log):
    evt = event(sns_record(AWS_EXAMPLE))
    with pytest.raises(RuntimeError):
        processor(infra, log, sns=FailingSns()).handle(evt)
    (key,) = keys(infra)                      # stored before the publish
    assert emails(infra) == []

    later = NOW + dt.timedelta(minutes=1)     # Lambda's retry of the same event
    out = processor(infra, log, now=later).handle(evt)
    assert out["keys"] == [key] and keys(infra) == [key]
    versions = infra.s3.list_object_versions(Bucket=REPORTS, Prefix=key)["Versions"]
    assert len(versions) == 2                 # one object, overwritten
    assert stored(infra, key)["processed_at"] == "2026-11-28T03:06:00Z"
    assert len(emails(infra)) == 1


def test_date_folder_comes_from_the_sns_timestamp(infra, log):
    late = dt.datetime(2026, 11, 29, 0, 0, 30, tzinfo=dt.timezone.utc)   # retried after midnight
    out = processor(infra, log, now=late).handle(event(sns_record(AWS_EXAMPLE, ts="2026-11-28T23:59:59.900Z")))
    assert out["keys"][0].startswith("anomalies/year=2026/month=11/day=28/anomaly-20261128T235959Z-")
    assert stored(infra, out["keys"][0])["processed_at"] == "2026-11-29T00:00:30Z"


def test_unreadable_sns_timestamp_falls_back_to_processing_time(infra, log):
    out = processor(infra, log).handle(event(sns_record(AWS_EXAMPLE, ts="yesterday")))
    assert out["keys"][0].startswith("anomalies/year=2026/month=11/day=28/anomaly-20261128T030500Z-")


def test_repeat_alerts_for_one_anomaly_are_each_stored_and_sent(infra, log):
    p = processor(infra, log)
    first = p.handle(event(sns_record(AWS_EXAMPLE, message_id="11111111-aaaa-bbbb-cccc-000000000001")))
    grown = example(impact={**AWS_EXAMPLE["impact"], "totalImpact": 1500})
    second = p.handle(event(sns_record(grown, message_id="22222222-aaaa-bbbb-cccc-000000000002",
                                       ts="2026-11-28T09:00:00.000Z")))
    stored_keys = keys(infra)
    assert len(stored_keys) == 2 and set(stored_keys) == {first["keys"][0], second["keys"][0]}
    assert first["keys"][0].endswith("-11111111-aaaa-bbbb-cccc-000000000001.json")   # full MessageId
    assert {stored(infra, k)["anomaly_id"] for k in stored_keys} == {AWS_EXAMPLE["anomalyId"]}
    assert len(emails(infra)) == 2


def test_several_records_in_one_event_are_each_processed(infra, log):
    out = processor(infra, log).handle(event(
        sns_record(AWS_EXAMPLE, message_id="m-1"),
        sns_record("garbage", message_id="m-2"),
        sns_record(example(anomalyId="other-anomaly"), message_id="m-3"),
    ))
    assert out["processed"] == 2 and out["unparsed"] == 1 and len(keys(infra)) == 3
    assert len(emails(infra)) == 3


def test_unsafe_characters_in_ids_are_replaced_in_the_key(infra, log):
    out = processor(infra, log).handle(event(sns_record(example(anomalyId="a/b c?d"), message_id="m/1")))
    assert out["keys"][0].endswith("-a_b_c_d-m_1.json")
    assert stored(infra, out["keys"][0])["anomaly_id"] == "a/b c?d"


def test_handler_reads_its_environment(infra, monkeypatch):
    monkeypatch.setenv("ALERTS_TOPIC_ARN", infra.topic)
    monkeypatch.setenv("REPORTS_BUCKET", REPORTS)
    out = app.handler(event(sns_record(AWS_EXAMPLE)), SimpleNamespace(aws_request_id="req-123456789"))
    assert out["processed"] == 1 and len(emails(infra)) == 1


# ------------------------------------------------ sample and template ----

def test_live_check_sample_message_reads_cleanly():
    raw = (REPO / "scenarios" / "anomaly-sample.json").read_text(encoding="utf-8")
    rec = app.normalise(raw)
    assert rec["warnings"] == []
    assert rec["anomaly_id"].startswith("finops-test-")
    assert rec["subscription_name"] == "finops-m3-sample"      # Phase 4 leaves these out (open issue 22)
    assert rec["service"] == "Amazon Elastic Compute Cloud - Compute" and rec["region"] == "ap-southeast-1"
    assert rec["impact_usd"] == 2.4
    assert app.anomaly_subject(rec) == ("[finops] Cost anomaly: USD 2.40 above expected - "
                                        "Amazon Elastic Compute Cloud… (ap-southeast-1)")


def test_template_declares_function_subscription_log_group_and_alarm():
    fn = framework_resource("AnomalyProcessorFunction")["Properties"]
    assert fn["FunctionName"] == "finops-anomaly-processor"
    assert fn["CodeUri"] == "src/anomaly_processor/"
    assert fn["Role"] == "AnomalyProcessorRole.Arn"
    assert fn["EventInvokeConfig"]["MaximumRetryAttempts"] == 2
    assert fn["LoggingConfig"]["LogGroup"] == "AnomalyProcessorLogGroup"
    sub = fn["Events"]["AnomalyRaw"]
    assert sub["Type"] == "SNS"
    assert sub["Properties"]["Topic"] == {"Fn::ImportValue": "${FoundationStackName}-AnomalyRawTopicArn"}
    assert set(fn["Environment"]["Variables"]) == {"ALERTS_TOPIC_ARN", "REPORTS_BUCKET"}

    group = framework_resource("AnomalyProcessorLogGroup")["Properties"]
    assert group == {"LogGroupName": "/aws/lambda/finops-anomaly-processor", "RetentionInDays": 30}

    statements = framework_resource("AnomalyProcessorRole")["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]
    by_sid = {s["Sid"]: s for s in statements}
    assert set(by_sid) == {"WriteAnomalies", "PublishAlerts", "OwnLogGroup"}
    assert by_sid["OwnLogGroup"]["Resource"] == "AnomalyProcessorLogGroup.Arn"     # D4: no fixed-name ARN left
    assert by_sid["WriteAnomalies"]["Action"] == "s3:PutObject"

    alarm = framework_resource("AnomalyProcessorErrorsAlarm")["Properties"]
    assert alarm["AlarmName"] == "finops-anomaly-processor-errors"
    assert alarm["Dimensions"] == [{"Name": "FunctionName", "Value": "AnomalyProcessorFunction"}]
    assert alarm["Threshold"] == 0 and alarm["ComparisonOperator"] == "GreaterThanThreshold"
    assert alarm["TreatMissingData"] == "notBreaching"
    assert alarm["AlarmActions"] == [{"Fn::ImportValue": "${FoundationStackName}-AlertsTopicArn"}]
