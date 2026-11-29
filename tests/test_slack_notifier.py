"""finops-slack-notifier, Step 3.8 (Plan 6.0_Final Phase 3 unit tests, pytest + moto).

No test contacts Slack: posts go to a fake opener. The webhook URL used here is
made up, and several tests check that it never appears in an error or a log line.
"""
import io
import json
import re
import socket
import tomllib
import urllib.error
from pathlib import Path
from types import SimpleNamespace

import boto3
import pytest

from anomaly_processor import app as anomaly_app
from conftest import _CfnLoader, foundation_resource, framework_resource
from slack_notifier import app

import yaml

SG = "ap-southeast-1"
REPO = Path(__file__).resolve().parent.parent
# Built in pieces so no webhook-shaped string appears in the source: GitHub push
# protection blocks any literal that looks like a Slack webhook URL, fake or not.
FAKE_URL = "https://hooks.slack.com/services/" + "TFAKE0000/" + "BFAKE0000/" + "notARealSecret" + "0123456789"
SECRET_NAME = "finops/slack-webhook"
ALERTS_TOPIC = "arn:aws:sns:ap-southeast-1:123456789012:finops-alerts"
APPROVAL_LINK = ("https://abcdefghijklmnopqrstuvwxyz012345.lambda-url.ap-southeast-1.on.aws/"
                 "?t=Zm9vYmFyYmF6cXV4cXV1eA&s=c2lnbmF0dXJlLXNpZ25hdHVyZQ")


# ---------------------------------------------------------------- helpers ----

class FakeResponse:
    def __init__(self, status=200, body=b"ok"):
        self.status = status
        self._body = body

    def read(self, n=-1):
        return self._body if n < 0 else self._body[:n]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeOpener:
    """Records each request; answers with a response or raises an exception."""

    def __init__(self, answer=None):
        self.answer = answer if answer is not None else FakeResponse()
        self.requests = []

    def open(self, request, timeout=None):
        self.requests.append({"url": request.full_url, "method": request.get_method(),
                              "timeout": timeout, "headers": dict(request.header_items()),
                              "payload": json.loads(request.data.decode("utf-8"))})
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer


class FixedWebhook:
    def __init__(self, url=FAKE_URL):
        self.url = url
        self.reads = 0

    def get(self):
        self.reads += 1
        return self.url


def sns_record(message, subject="[finops] 1 new finding - DRY_RUN (LAB)", message_id="mid-0001"):
    sns = {"Type": "Notification", "MessageId": message_id, "TopicArn": ALERTS_TOPIC,
           "Message": message, "Timestamp": "2026-11-29T03:15:04.000Z"}
    if subject is not None:
        sns["Subject"] = subject
    return {"EventSource": "aws:sns", "EventSubscriptionArn": f"{ALERTS_TOPIC}:sub", "Sns": sns}


def event(*records):
    return {"Records": list(records)}


def code_text(block):
    """The text inside a code-block section, without the fences."""
    text = block["text"]["text"]
    assert text.startswith("```\n") and text.endswith("\n```")
    return text[4:-4]


def notifier(log, opener=None, webhook=None):
    return app.Notifier(webhook or FixedWebhook(), log, opener=opener or FakeOpener())


DIGEST = "\n".join([
    "FinOps framework digest, run 2728d21b-514 at 2026-11-25T09:15:04Z",
    "Mode: DRY_RUN   Safety profile: LAB   Profile: TEST   AllowAutoDestructive: false",
    "",
    "1. vol-04bf7664ffd53c9a6  [ebs-unattached]  ap-southeast-1",
    "   Est. monthly cost: USD 0.10",
    "   Action that would follow: would snapshot-and-delete (no action in DRY_RUN)",
    "   Why: unattached past grace",
    "   ARN: arn:aws:ec2:ap-southeast-1:048792022733:volume/vol-04bf7664ffd53c9a6",
    "",
    "Total est. monthly cost of these findings: USD 0.10",
])

ALARM = {
    "AlarmName": "finops-remediator-errors",
    "AlarmDescription": "finops-remediator reported a Lambda error (failed or timed-out run).",
    "AWSAccountId": "048792022733",
    "NewStateValue": "ALARM",
    "NewStateReason": "Threshold Crossed: 1 datapoint [1.0 (29/11/26 03:15:00)] was greater than the threshold (0.0).",
    "StateChangeTime": "2026-11-29T03:20:41.123+0000",
    "Region": "Asia Pacific (Singapore)",
    "OldStateValue": "OK",
    "Trigger": {"MetricName": "Errors", "Namespace": "AWS/Lambda"},
}


# ------------------------------------------------------------- formatting ----

def test_plain_message_has_bold_subject_header_and_code_block():
    payload, facts = app.build_payload("[finops] 1 new finding - DRY_RUN (LAB)", DIGEST)
    assert payload["text"] == "[finops] 1 new finding - DRY_RUN (LAB)"
    header, body = payload["blocks"]
    assert header == {"type": "section",
                      "text": {"type": "mrkdwn", "text": "*[finops] 1 new finding - DRY_RUN (LAB)*"}}
    assert code_text(body) == DIGEST
    assert facts == {"alarm": False, "blocks": 2, "links_removed": 0, "truncated_chars": 0}


def test_ampersand_and_angle_brackets_are_escaped_everywhere():
    payload, _ = app.build_payload("Cost <spike> & more", "a < b && c > d\n<!channel>")
    assert payload["text"] == "Cost &lt;spike&gt; &amp; more"
    assert payload["blocks"][0]["text"]["text"] == "*Cost &lt;spike&gt; &amp; more*"
    assert code_text(payload["blocks"][1]) == "a &lt; b &amp;&amp; c &gt; d\n&lt;!channel&gt;"


@pytest.mark.parametrize("subject", [None, "", "   "])
def test_missing_subject_gets_a_fallback_header(subject):
    payload, _ = app.build_payload(subject, "body")
    assert payload["text"] == app.NO_SUBJECT
    assert payload["blocks"][0]["text"]["text"] == f"*{app.NO_SUBJECT}*"


def test_empty_message_still_posts_a_readable_block():
    payload, _ = app.build_payload("[finops] x", None)
    assert code_text(payload["blocks"][1]) == "(empty message)"


def test_cloudwatch_alarm_json_is_shown_as_name_state_reason_and_time():
    subject = 'ALARM: "finops-remediator-errors" in Asia Pacific (Singapore)'
    payload, facts = app.build_payload(subject, json.dumps(ALARM))
    assert facts["alarm"] is True
    assert code_text(payload["blocks"][1]) == "\n".join([
        "Alarm:   finops-remediator-errors",
        "State:   ALARM",
        f"Reason:  {ALARM['NewStateReason']}",
        "Time:    2026-11-29T03:20:41.123+0000",
    ])
    assert "AWSAccountId" not in json.dumps(payload)


def test_alarm_json_with_missing_fields_shows_unknown():
    text = app.alarm_text(json.dumps({"AlarmName": "finops-scanners-errors", "NewStateValue": ""}))
    assert text.splitlines() == ["Alarm:   finops-scanners-errors", "State:   unknown",
                                 "Reason:  unknown", "Time:    unknown"]


@pytest.mark.parametrize("message", ['{"anomalyId": "x"}', "[1, 2]", "not json {", '"text"', "{}"])
def test_json_that_is_not_an_alarm_is_shown_as_sent(message):
    payload, facts = app.build_payload("[finops] x", message)
    assert facts["alarm"] is False
    assert code_text(payload["blocks"][1]) == app.escape(message)


def test_three_backticks_in_the_message_do_not_end_the_code_block():
    payload, _ = app.build_payload("[finops] x", "before ``` after")
    inner = code_text(payload["blocks"][1])
    assert "```" not in inner and inner == "before ` ` ` after"


def test_unicode_is_kept_and_the_payload_is_valid_utf8_json():
    subject = "[finops] Cost anomaly: USD 2.40 above expected - Amazon Elastic Compute Cloud… (ap-southeast-1)"
    payload, _ = app.build_payload(subject, "Région: ap-southeast-1 ✓ 数据")
    opener = FakeOpener()
    app.post_webhook(FAKE_URL, payload, opener=opener)
    sent = opener.requests[0]["payload"]
    assert sent["text"] == subject
    assert code_text(sent["blocks"][1]) == "Région: ap-southeast-1 ✓ 数据"


# -------------------------------------------------------- split and cut ----

def test_long_message_is_split_at_line_ends_into_blocks_within_the_limit():
    lines = [f"{i:04d} " + "x" * 95 for i in range(120)]           # 120 lines of 100 characters
    payload, facts = app.build_payload("[finops] long", "\n".join(lines))
    body_blocks = payload["blocks"][1:]
    assert len(body_blocks) == 5 and facts["truncated_chars"] == 0
    assert all(len(b["text"]["text"]) <= app.BLOCK_TEXT_MAX for b in body_blocks)
    rejoined = "\n".join(code_text(b) for b in body_blocks)
    assert rejoined.split("\n") == lines                            # nothing lost, no line cut


def test_one_very_long_line_is_hard_split_without_cutting_an_entity():
    line = ("ab&" * 3000)                                           # 9,000 characters, 15,000 escaped
    payload, _ = app.build_payload("[finops] wide", line)
    pieces = [code_text(b) for b in payload["blocks"][1:]]
    assert all(len(b["text"]["text"]) <= app.BLOCK_TEXT_MAX for b in payload["blocks"])
    for piece in pieces:
        assert not re.search(r"&[a-z]{0,3}$", piece), "an entity was cut at the end of a block"
        assert re.fullmatch(r"(ab|&amp;|a|b)*", piece)
    assert "".join(pieces) == app.escape(line)


def test_too_long_a_message_is_cut_at_45_blocks_with_a_note():
    text = "\n".join("y" * 2000 for _ in range(60))                  # 60 blocks' worth
    payload, facts = app.build_payload("[finops] huge", text)
    assert len(payload["blocks"]) == app.MAX_BLOCKS == 45
    note = payload["blocks"][-1]
    assert note["type"] == "context"
    assert "The full text is in the finops-alerts email." in note["elements"][0]["text"]
    assert facts["truncated_chars"] == 17 * 2000                    # 43 body blocks kept of 60
    assert f"{facts['truncated_chars']:,} more characters" in note["elements"][0]["text"]


# -------------------------------------------------------- approval links ----

def test_approval_link_in_the_body_is_removed():
    message = f"Open this link:\n{APPROVAL_LINK}\nThe link works once."
    payload, facts = app.build_payload("[finops] x", message)
    inner = code_text(payload["blocks"][1])
    assert "lambda-url" not in json.dumps(payload) and "?t=" not in inner
    assert inner == f"Open this link:\n{app.LINK_REMOVED}\nThe link works once."
    assert facts["links_removed"] == 1


@pytest.mark.parametrize("link", [
    APPROVAL_LINK,
    "https://ABCDEF.LAMBDA-URL.US-EAST-1.ON.AWS/?t=a&s=b",
    "http://abc.lambda-url.eu-west-2.on.aws",
    "https://abc.lambda-url.ap-southeast-1.on.aws/path?x=1",
])
def test_every_function_url_form_is_removed_from_subject_and_body(link):
    payload, facts = app.build_payload(f"see {link}", f"({link}) and <{link}>")
    assert "lambda-url" not in json.dumps(payload).lower()
    assert facts["links_removed"] == 3


def test_other_links_are_kept():
    console = "https://console.aws.amazon.com/cost-management/home#/anomaly-detection/monitors/x"
    payload, facts = app.build_payload("[finops] x", f"AWS console:   {console}")
    assert console in code_text(payload["blocks"][1]) and facts["links_removed"] == 0


def test_template_never_subscribes_the_notifier_to_finops_approvals():
    events = framework_resource("SlackNotifierFunction")["Properties"]["Events"]
    assert [e["Properties"]["Topic"] for e in events.values()] == [
        {"Fn::ImportValue": "${FoundationStackName}-AlertsTopicArn"}]
    assert "ApprovalsTopicArn" not in json.dumps(events)


# ---------------------------------------------------------------- webhook ----

def test_post_sends_json_with_a_5_second_timeout_and_accepts_200_ok():
    opener = FakeOpener()
    payload, _ = app.build_payload("[finops] x", "y")
    assert app.post_webhook(FAKE_URL, payload, opener=opener) == 200
    req = opener.requests[0]
    assert req["url"] == FAKE_URL and req["method"] == "POST" and req["timeout"] == 5
    assert req["headers"]["Content-type"].startswith("application/json")
    assert req["payload"] == payload


@pytest.mark.parametrize("answer, expected", [
    (FakeResponse(200, b"invalid_payload"), "Slack answered HTTP 200 without ok"),
    (FakeResponse(204, b""), "Slack answered HTTP 204 without ok"),
    (urllib.error.HTTPError(FAKE_URL, 404, "Not Found", {}, io.BytesIO(b"no_service")),
     "Slack answered HTTP 404"),
    (urllib.error.HTTPError(FAKE_URL, 302, "Found", {"Location": "https://x"}, io.BytesIO(b"")),
     "Slack answered HTTP 302"),
    (TimeoutError("timed out"), "post to Slack failed: TimeoutError"),
    (socket.timeout("timed out"), "post to Slack failed: TimeoutError"),
    (urllib.error.URLError(f"cannot reach {FAKE_URL}"), "post to Slack failed: URLError"),
    (ConnectionResetError("reset"), "post to Slack failed: ConnectionResetError"),
])
def test_any_non_ok_answer_raises_without_the_url(answer, expected):
    with pytest.raises(app.SlackError) as err:
        app.post_webhook(FAKE_URL, {"text": "x"}, opener=FakeOpener(answer))
    assert str(err.value) == expected
    # No chained exception (it could carry the request) in the traceback Lambda logs.
    assert err.value.__cause__ is None
    assert err.value.__context__ is None or err.value.__suppress_context__
    assert "hooks.slack.com" not in str(err.value)


@pytest.mark.parametrize("url", ["", None, "https://example.com/services/x",
                                 "http://hooks.slack.com/services/x",
                                 "https://hooks.slack.com.evil.example/services/x"])
def test_a_secret_that_is_not_a_slack_webhook_is_never_posted_to(url):
    opener = FakeOpener()
    with pytest.raises(app.SlackError, match="not a Slack incoming-webhook URL"):
        app.post_webhook(url, {"text": "x"}, opener=opener)
    assert opener.requests == []


def test_redirects_are_not_followed():
    handler = app._NoRedirect()
    assert handler.redirect_request(None, None, 302, "Found", {}, "https://elsewhere.example/") is None
    assert any(isinstance(h, app._NoRedirect) for h in app._OPENER.handlers)


def test_failed_post_is_logged_without_the_url_and_raises(log, capsys):
    opener = FakeOpener(urllib.error.HTTPError(FAKE_URL, 403, "Forbidden", {}, io.BytesIO(b"")))
    with pytest.raises(app.SlackError):
        notifier(log, opener=opener).handle(event(sns_record("body")))
    out = capsys.readouterr().out
    assert "slack_post_failed" in out and "HTTP 403" in out
    assert "hooks.slack.com" not in out and "notARealSecret" not in out


# ---------------------------------------------------------- secret cache ----

class CountingSecrets:
    def __init__(self, client):
        self.client = client
        self.calls = 0

    def get_secret_value(self, **kw):
        self.calls += 1
        return self.client.get_secret_value(**kw)


@pytest.fixture
def secret(aws):
    sm = boto3.client("secretsmanager", region_name=SG)
    arn = sm.create_secret(Name=SECRET_NAME, SecretString=FAKE_URL)["ARN"]
    return SimpleNamespace(arn=arn, client=CountingSecrets(sm), sm=sm)


def test_secret_is_read_once_and_cached_for_5_minutes(secret):
    clock = SimpleNamespace(t=1000.0)
    cache = app.WebhookCache(secret.arn, client=secret.client, clock=lambda: clock.t)
    assert cache.get() == FAKE_URL
    clock.t += 299
    assert cache.get() == FAKE_URL
    assert secret.client.calls == 1


def test_secret_is_read_again_after_the_cache_expires(secret):
    clock = SimpleNamespace(t=1000.0)
    cache = app.WebhookCache(secret.arn, client=secret.client, clock=lambda: clock.t)
    cache.get()
    new_url = FAKE_URL.replace("0123456789", "9876543210")
    secret.sm.put_secret_value(SecretId=secret.arn, SecretString=new_url)
    clock.t += 300
    assert cache.get() == new_url
    assert secret.client.calls == 2


# ---------------------------------------------------------------- handler ----

def test_handler_reads_the_secret_and_posts_once_per_record(secret, monkeypatch, capsys):
    monkeypatch.setenv("SLACK_SECRET_ARN", secret.arn)
    monkeypatch.setattr(app, "_CACHE", {})
    opener = FakeOpener()
    monkeypatch.setattr(app, "_OPENER", opener)
    out = app.handler(event(sns_record(DIGEST, message_id="m1"), sns_record("second", message_id="m2")),
                      SimpleNamespace(aws_request_id="req-123456789"))
    assert out == {"component": "slack-notifier", "posted": 2, "ignored": 0}
    assert [code_text(r["payload"]["blocks"][1]) for r in opener.requests] == [DIGEST, "second"]
    assert all(r["url"] == FAKE_URL for r in opener.requests)
    logged = capsys.readouterr().out
    assert logged.count('"event": "slack_posted"') == 2
    assert "hooks.slack.com" not in logged and "notARealSecret" not in logged


def test_warm_invocations_reuse_the_cached_secret(secret, monkeypatch):
    monkeypatch.setenv("SLACK_SECRET_ARN", secret.arn)
    monkeypatch.setattr(app, "_CACHE", {})
    monkeypatch.setattr(app, "_OPENER", FakeOpener())
    app.handler(event(sns_record("one")), None)
    cache = app._CACHE[secret.arn]
    cache._client = secret.client
    app.handler(event(sns_record("two")), None)
    assert secret.client.calls == 0                                  # second call served from cache


@pytest.mark.parametrize("bad_event", [{}, {"Records": []}, {"Records": [{"s3": {}}]},
                                       {"source": "schedule"}, [], "text"])
def test_event_not_from_sns_is_ignored_without_reading_the_secret(bad_event, log):
    webhook, opener = FixedWebhook(), FakeOpener()
    out = app.Notifier(webhook, log, opener=opener).handle(bad_event)
    assert out == {"component": "slack-notifier", "posted": 0, "ignored": 1}
    assert webhook.reads == 0 and opener.requests == []


def test_anomaly_alert_reaches_slack_as_the_email_has_it(log):
    """The Step 3.8c check: the anomaly processor's email text, unchanged in Slack."""
    msg = json.loads((REPO / "scenarios" / "anomaly-sample.json").read_text(encoding="utf-8"))
    rec = {"record_type": "anomaly", **anomaly_app.normalise(json.dumps(msg))}
    subject = anomaly_app.anomaly_subject(rec)
    body = anomaly_app.anomaly_body(rec, "finops-reports-test", "anomalies/x.json")
    opener = FakeOpener()
    notifier(log, opener=opener).handle(event(sns_record(body, subject=subject)))
    sent = opener.requests[0]["payload"]
    assert sent["text"] == app.escape(subject)
    assert "\n".join(code_text(b) for b in sent["blocks"][1:]) == app.escape(body)


# --------------------------------------------------------------- templates ----

def test_framework_template_declares_function_role_log_group_alarm_and_output():
    fn = framework_resource("SlackNotifierFunction")
    props = fn["Properties"]
    assert fn["Condition"] == "SlackEnabled"
    assert props["FunctionName"] == "finops-slack-notifier"
    assert props["CodeUri"] == "src/slack_notifier/"
    assert props["Role"] == "SlackNotifierRole.Arn"
    assert props["MemorySize"] == 128 and props["Timeout"] == 15
    assert props["EventInvokeConfig"]["MaximumRetryAttempts"] == 2
    assert props["LoggingConfig"]["LogGroup"] == "SlackNotifierLogGroup"
    assert props["Environment"]["Variables"] == {
        "SLACK_SECRET_ARN": {"Fn::ImportValue": "${FoundationStackName}-SlackWebhookSecretArn"}}

    group = framework_resource("SlackNotifierLogGroup")
    assert group["Condition"] == "SlackEnabled"
    assert group["Properties"] == {"LogGroupName": "/aws/lambda/finops-slack-notifier", "RetentionInDays": 30}

    role = framework_resource("SlackNotifierRole")
    statements = role["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]
    by_sid = {s["Sid"]: s for s in statements}
    assert role["Condition"] == "SlackEnabled"
    assert set(by_sid) == {"ReadSlackWebhook", "OwnLogGroup"}
    assert by_sid["ReadSlackWebhook"]["Action"] == "secretsmanager:GetSecretValue"
    assert by_sid["ReadSlackWebhook"]["Resource"] == {         # D4: exact ARN, no ?????? pattern
        "Fn::ImportValue": "${FoundationStackName}-SlackWebhookSecretArn"}
    assert by_sid["OwnLogGroup"]["Resource"] == "SlackNotifierLogGroup.Arn"

    alarm = framework_resource("SlackNotifierErrorsAlarm")
    assert alarm["Condition"] == "SlackEnabled"
    a = alarm["Properties"]
    assert a["AlarmName"] == "finops-slack-notifier-errors"
    assert a["Dimensions"] == [{"Name": "FunctionName", "Value": "SlackNotifierFunction"}]
    assert a["Threshold"] == 0 and a["ComparisonOperator"] == "GreaterThanThreshold"
    assert a["TreatMissingData"] == "notBreaching"
    assert a["AlarmActions"] == [{"Fn::ImportValue": "${FoundationStackName}-AlertsTopicArn"}]

    template = yaml.load((REPO / "template.yaml").read_text(encoding="utf-8"), Loader=_CfnLoader)
    assert template["Outputs"]["SlackNotifierFunctionName"] == {
        "Condition": "SlackEnabled", "Value": "SlackNotifierFunction"}
    assert "secret:finops/slack-webhook" not in (REPO / "template.yaml").read_text(encoding="utf-8")


def test_foundation_template_declares_noecho_parameter_rule_secret_and_export():
    template = yaml.load((REPO / "foundation.yaml").read_text(encoding="utf-8"), Loader=_CfnLoader)
    param = template["Parameters"]["SlackWebhookUrl"]
    assert param["NoEcho"] is True and param["Default"] == ""
    pattern = re.compile(param["AllowedPattern"])
    assert pattern.fullmatch("") and pattern.fullmatch(FAKE_URL)
    assert not pattern.fullmatch("https://example.com/hooks.slack.com/services/x")
    assert template["Parameters"]["EnableSlack"]["Default"] == "false"
    assert template["Rules"]["SlackWebhookRequired"]["RuleCondition"] == ["EnableSlack", "true"]
    assert template["Conditions"]["SlackEnabled"] == ["EnableSlack", "true"]

    secret = foundation_resource("SlackWebhookSecret")
    assert secret["Condition"] == "SlackEnabled"
    assert secret["Properties"]["Name"] == SECRET_NAME
    assert secret["Properties"]["SecretString"] == "SlackWebhookUrl"
    assert "DeletionPolicy" not in secret and "UpdateReplacePolicy" not in secret

    out = template["Outputs"]["SlackWebhookSecretArn"]
    assert out["Condition"] == "SlackEnabled"
    assert out["Export"]["Name"] == "${AWS::StackName}-SlackWebhookSecretArn"


def test_samconfig_enables_slack_in_both_stacks_and_holds_no_url():
    text = (REPO / "samconfig.toml").read_text(encoding="utf-8")
    config = tomllib.loads(text)
    for stack in ("foundation", "framework"):
        assert 'EnableSlack="true"' in config[stack]["deploy"]["parameters"]["parameter_overrides"]
    assert "hooks.slack.com" not in text and "SlackWebhookUrl" not in text


def test_deploy_script_never_reads_or_prints_the_secret():
    script = (REPO / "deploy.sh").read_text(encoding="utf-8")
    assert "get-secret-value" not in script
    assert 'echo "$SLACK_WEBHOOK_URL"' not in script and "set -x" not in script
    # One Key=Value argument each, no quotes: sam.cmd (cmd.exe) breaks on quoted, spaced arguments.
    assert '"SlackWebhookUrl=$SLACK_WEBHOOK_URL"' in script
    assert '--parameter-overrides "${PAIRS[@]}"' in script
    assert '"${FOUNDATION_ARGS[@]}"' in script
    # Step 3.8b: no argument may carry a \r (Windows Python output), or Git Bash
    # quotes it and cmd.exe breaks the sam.cmd path.
    assert "sys.stdout.buffer.write" in script and "| tr -d '\\r'" in script
    assert '[[ "$pair" =~ ^[A-Za-z0-9]+=[A-Za-z0-9@._:/+-]+$ ]]' in script
