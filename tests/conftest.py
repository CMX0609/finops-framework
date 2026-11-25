"""Shared fixtures. pytest + moto only: no test makes a live AWS call."""
import sys

# Keep __pycache__ out of layers/common/, because sam deploy zips that folder as is.
sys.dont_write_bytecode = True

from pathlib import Path  # noqa: E402

import boto3  # noqa: E402
import pytest  # noqa: E402
import yaml  # noqa: E402
from moto import mock_aws  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
HOME_REGION = "ap-southeast-1"


class _CfnLoader(yaml.SafeLoader):
    """Reads CloudFormation YAML: short-form tags (!Sub, !Ref ...) become plain values."""


def _any_tag(loader, _suffix, node):
    if isinstance(node, yaml.ScalarNode):
        return loader.construct_scalar(node)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node, deep=True)
    return loader.construct_mapping(node, deep=True)


_CfnLoader.add_multi_constructor("!", _any_tag)


def foundation_resource(logical_id):
    template = yaml.load((REPO / "foundation.yaml").read_text(encoding="utf-8"), Loader=_CfnLoader)
    return template["Resources"][logical_id]


def framework_resource(logical_id):
    template = yaml.load((REPO / "template.yaml").read_text(encoding="utf-8"), Loader=_CfnLoader)
    return template["Resources"][logical_id]


@pytest.fixture(autouse=True)
def aws_env(monkeypatch):
    """Fake credentials, home region, and no SSO profile, so nothing reaches AWS."""
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", HOME_REGION)
    monkeypatch.setenv("AWS_REGION", HOME_REGION)


@pytest.fixture(autouse=True)
def fresh_session():
    """The layer shares one boto3 Session per invocation; start each test clean."""
    from finops_common.regions import reset_session
    reset_session()
    yield
    reset_session()


@pytest.fixture
def aws():
    with mock_aws():
        yield


@pytest.fixture
def state_table(aws):
    """finops-resource-state built from foundation.yaml's ResourceStateTable."""
    props = foundation_resource("ResourceStateTable")["Properties"]
    ddb = boto3.resource("dynamodb", region_name=HOME_REGION)
    table = ddb.create_table(
        TableName=props["TableName"],
        BillingMode=props["BillingMode"],
        AttributeDefinitions=props["AttributeDefinitions"],
        KeySchema=props["KeySchema"],
        GlobalSecondaryIndexes=props["GlobalSecondaryIndexes"],
    )
    table.wait_until_exists()
    return table


@pytest.fixture
def approvals_table(aws):
    """finops-approvals built from template.yaml's ApprovalsTable."""
    props = framework_resource("ApprovalsTable")["Properties"]
    ddb = boto3.resource("dynamodb", region_name=HOME_REGION)
    table = ddb.create_table(
        TableName=props["TableName"],
        BillingMode=props["BillingMode"],
        AttributeDefinitions=props["AttributeDefinitions"],
        KeySchema=props["KeySchema"],
    )
    table.wait_until_exists()
    return table


@pytest.fixture
def log():
    from finops_common.log import get_logger
    return get_logger("test")
