"""Scenario template and estate file, Step 4.5 (design document 14.5 and 14.6; pytest + moto)."""
import datetime as dt
import importlib.util
import json

import boto3
import pytest
import yaml
from moto import mock_aws

from conftest import REPO, _CfnLoader
from finops_common import prices
from reporter import app as reporter

SG = "ap-southeast-1"
NOW = dt.datetime(2026, 12, 1, 7, 20, 0, tzinfo=dt.timezone.utc)

_spec = importlib.util.spec_from_file_location("estate", REPO / "scenarios" / "estate.py")
estate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(estate)


@pytest.fixture(scope="module")
def tpl():
    return yaml.load((REPO / "scenarios" / "template.yaml").read_text(encoding="utf-8"), Loader=_CfnLoader)


def tags(res):
    props = res["Properties"]
    return {t["Key"]: t["Value"] for t in props.get("Tags", props.get("HostedZoneTags", []))}


# ---------------------------------------------------------- template ----

def test_estate_script_never_writes_bytecode_into_the_layer():
    # open issue 27: a __pycache__ in layers/common becomes a new layer version
    src = (REPO / "scenarios" / "estate.py").read_text(encoding="utf-8")
    assert src.index("sys.dont_write_bytecode = True") < src.index("from finops_common import")


def test_parameters_and_switches_default_off(tpl):
    p = tpl["Parameters"]
    assert p["ScenarioSet"]["AllowedValues"] == ["ALL", "S6_ONLY"] and p["ScenarioSet"]["Default"] == "ALL"
    for name in ("IncludeRds", "IncludeDnsZone", "IncludeNvme", "IncludeLoad"):
        assert p[name]["Default"] == "false"
    assert p["AmiId"]["Default"] == "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"


def test_every_scenario_resource_is_in_the_right_set(tpl):
    cond = {k: v.get("Condition") for k, v in tpl["Resources"].items()}
    core = {"ScenarioSecurityGroup", "S1Instance", "S1nInstance", "S2nVolume", "S2nAttachment",
            "S2Volume", "S3Eip", "S7Instance"}
    assert {k for k, v in cond.items() if v == "IsAll"} == core
    assert {k for k, v in cond.items() if v == "WithDnsZone"} == {"S3nEip", "S3nHostedZone", "S3nRecord"}
    assert {k for k, v in cond.items() if v == "WithRds"} == {"S4Database"}
    assert {k for k, v in cond.items() if v == "WithNvme"} == {"S8dInstance"}
    assert {k for k, v in cond.items() if v == "WithLoad"} == {"S9Instance"}
    assert {k for k, v in cond.items() if v == "IsS6Only"} == {"S6Volume"}


def test_tags_finops_test_project_and_costcenter_except_s5_targets(tpl):
    for logical, res in tpl["Resources"].items():
        if res["Type"] in ("AWS::EC2::VolumeAttachment", "AWS::Route53::RecordSet"):
            continue
        t = tags(res)
        assert t["finops-test"] == "true" and t["Project"] == "finops-scenarios", logical
        assert t["Project"] != "finops-framework"
        assert "finops-scenario" in t, logical
        if logical in ("S1Instance", "S4Database"):                 # S5 targets (S1r inherits from S1)
            assert "CostCenter" not in t, logical
        else:
            assert t["CostCenter"] == "finops-scenarios", logical
    assert tags(tpl["Resources"]["S7Instance"])["finops-exclude"] == "true"
    assert all("finops-exclude" not in tags(r) for k, r in tpl["Resources"].items()
               if k != "S7Instance" and r["Type"] not in ("AWS::EC2::VolumeAttachment", "AWS::Route53::RecordSet"))


def test_instances_have_no_public_ip_standard_credits_and_a_tagged_gp3_root(tpl):
    instances = {k: r["Properties"] for k, r in tpl["Resources"].items() if r["Type"] == "AWS::EC2::Instance"}
    assert set(instances) == {"S1Instance", "S1nInstance", "S7Instance", "S8dInstance", "S9Instance"}
    for logical, p in instances.items():
        [nic] = p["NetworkInterfaces"]
        assert nic["AssociatePublicIpAddress"] is False, logical
        assert p["PropagateTagsToVolumeOnCreation"] is True
        [root] = p["BlockDeviceMappings"]
        assert root["DeviceName"] == "/dev/xvda" and root["Ebs"]["VolumeType"] == "gp3"
        assert p["MetadataOptions"]["HttpTokens"] == "required"
        assert "KeyName" not in p
        if p["InstanceType"].startswith("t3."):
            assert p["CreditSpecification"]["CPUCredits"] == "standard", logical
    types = {k: p["InstanceType"] for k, p in instances.items()}
    assert types == {"S1Instance": "t3.micro", "S1nInstance": "t3.micro", "S7Instance": "t3.micro",
                     "S8dInstance": "c5d.large", "S9Instance": "m5.large"}
    assert all(prices.ec2_hourly(SG, t) for t in types.values())          # every type is priceable


def test_busy_instances_run_the_repository_load_script(tpl):
    load = (REPO / "scenarios" / "busy-load.sh").read_text(encoding="utf-8")
    for logical in ("S1nInstance", "S9Instance"):
        assert tpl["Resources"][logical]["Properties"]["UserData"].strip() == load.strip()
    assert "UserData" not in tpl["Resources"]["S1Instance"]["Properties"]


def test_security_group_has_no_inbound_rules(tpl):
    assert "SecurityGroupIngress" not in tpl["Resources"]["ScenarioSecurityGroup"]["Properties"]


def test_database_settings(tpl):
    db = tpl["Resources"]["S4Database"]
    p = db["Properties"]
    assert db["DeletionPolicy"] == "Delete" and db["UpdateReplacePolicy"] == "Delete"
    assert p["ManageMasterUserPassword"] is True and "MasterUserPassword" not in p
    assert "DBInstanceIdentifier" not in p                      # new ARN every session
    assert (p["Engine"], p["DBInstanceClass"], p["StorageType"], p["AllocatedStorage"]) == \
           ("postgres", "db.t4g.micro", "gp3", "20")
    assert p["CopyTagsToSnapshot"] is True and p["PubliclyAccessible"] is False
    assert p["BackupRetentionPeriod"] == 0 and p["MultiAZ"] is False
    assert prices.rds_hourly(SG, p["DBInstanceClass"], p["Engine"]) == 0.025


def test_s3n_record_points_at_its_address_in_a_private_zone(tpl):
    r = tpl["Resources"]
    assert r["S3nRecord"]["Properties"]["Type"] == "A"
    assert r["S3nRecord"]["Properties"]["ResourceRecords"] == ["S3nEip"]
    assert r["S3nHostedZone"]["Properties"]["VPCs"][0]["VPCId"] == "VpcId"


def test_volumes_are_1_gib_gp3(tpl):
    for logical in ("S2Volume", "S2nVolume", "S6Volume"):
        p = tpl["Resources"][logical]["Properties"]
        assert (p["Size"], p["VolumeType"]) == (1, "gp3"), logical


def test_all_set_requires_network_parameters(tpl):
    rule = tpl["Rules"]["AllNeedsNetwork"]
    assert rule["RuleCondition"] == ["ScenarioSet", "ALL"]
    assert len(rule["Assertions"]) == 2


# ------------------------------------------------------------ estate ----

@pytest.fixture
def estate_aws(aws_env):
    with mock_aws():
        ec2 = boto3.client("ec2", region_name=SG)
        rds = boto3.client("rds", region_name=SG)
        s3 = boto3.client("s3", region_name=SG)
        yield ec2, rds, s3, None


def _instance(ec2, itype, scenario):
    # Amazon Linux 2023's root device is /dev/xvda, as in the template.
    ami = next(i["ImageId"] for i in ec2.describe_images(Owners=["amazon"])["Images"]
               if i.get("RootDeviceName") == "/dev/xvda")
    inst = ec2.run_instances(ImageId=ami, InstanceType=itype, MinCount=1, MaxCount=1,
                             BlockDeviceMappings=[{"DeviceName": "/dev/xvda",
                                                   "Ebs": {"VolumeSize": 8, "VolumeType": "gp3"}}],
                             TagSpecifications=[{"ResourceType": "instance",
                                                 "Tags": [{"Key": "finops-scenario", "Value": scenario}]}])
    return inst["Instances"][0]["InstanceId"]


def _volume(ec2, scenario, size=1):
    return ec2.create_volume(AvailabilityZone=f"{SG}a", Size=size, VolumeType="gp3",
                             TagSpecifications=[{"ResourceType": "volume",
                                                 "Tags": [{"Key": "finops-scenario", "Value": scenario}]}])["VolumeId"]


def test_collect_prices_each_resource_from_the_static_table(estate_aws):
    ec2, rds, _s3, _cfn = estate_aws
    i1 = _instance(ec2, "t3.micro", "S1")
    v2 = _volume(ec2, "S2")
    alloc = ec2.allocate_address(Domain="vpc")
    ec2.create_tags(Resources=[alloc["AllocationId"]], Tags=[{"Key": "finops-scenario", "Value": "S3"}])
    rds.create_db_instance(DBInstanceIdentifier="finops-scenarios-s4database-abc", Engine="postgres",
                           DBInstanceClass="db.t4g.micro", AllocatedStorage=20, StorageType="gp3",
                           MasterUsername="finops", MasterUserPassword="not-a-real-password",
                           Tags=[{"Key": "finops-scenario", "Value": "S4"}])
    resources = [("S1Instance", "AWS::EC2::Instance", i1), ("S2Volume", "AWS::EC2::Volume", v2),
                 ("S3Eip", "AWS::EC2::EIP", alloc["PublicIp"]),
                 ("S4Database", "AWS::RDS::DBInstance", "finops-scenarios-s4database-abc"),
                 ("S3nHostedZone", "AWS::Route53::HostedZone", "Z123"),
                 ("ScenarioSecurityGroup", "AWS::EC2::SecurityGroup", "sg-1")]
    priced, not_priced = estate.collect(SG, resources, ec2, rds)
    by = {r["scenario"]: r for r in priced}
    assert by["S1"]["monthly_usd"] == 9.636 and by["S1"]["kind"] == "ec2-instance"
    assert by["S1r"]["monthly_usd"] == 0.768 and by["S1r"]["detail"] == "8 GiB gp3"
    assert by["S2"]["monthly_usd"] == 0.096
    assert by["S3"]["monthly_usd"] == 3.65 and by["S3"]["id"] == alloc["AllocationId"]
    assert by["S4"]["monthly_usd"] == 18.25 and by["S4 storage"]["monthly_usd"] == 2.76
    assert {n["type"] for n in not_priced} == {"AWS::Route53::HostedZone", "AWS::EC2::SecurityGroup"}
    assert "12 hours" in next(n["reason"] for n in not_priced if n["type"] == "AWS::Route53::HostedZone")


def test_root_volumes_other_than_s1_are_labelled_by_their_instance(estate_aws):
    ec2, rds, _s3, _cfn = estate_aws
    i = _instance(ec2, "t3.micro", "S1n")
    priced, _ = estate.collect(SG, [("S1nInstance", "AWS::EC2::Instance", i)], ec2, rds)
    assert [r["scenario"] for r in priced] == ["S1n", "S1n root"]


def test_unpriceable_or_unknown_resources_stop_the_script(estate_aws, monkeypatch):
    ec2, rds, _s3, _cfn = estate_aws
    i = _instance(ec2, "t3.micro", "S1")
    monkeypatch.setitem(prices.EC2_HOURLY[SG], "t3.micro", None)
    with pytest.raises(estate.EstateError, match="no price"):
        estate.collect(SG, [("S1Instance", "AWS::EC2::Instance", i)], ec2, rds)
    with pytest.raises(estate.EstateError, match="no pricing rule"):
        estate.collect(SG, [("X", "AWS::SQS::Queue", "q")], ec2, rds)


def test_estate_file_is_what_the_reporter_reads(estate_aws):
    ec2, rds, s3, _cfn = estate_aws
    s3.create_bucket(Bucket="reports", CreateBucketConfiguration={"LocationConstraint": SG})
    priced, not_priced = estate.collect(SG, [("S2Volume", "AWS::EC2::Volume", _volume(ec2, "S2"))], ec2, rds)
    body = estate.build(NOW, [SG], priced, not_priced)
    key = estate.estate_key(NOW)
    assert key == "costs/estate/estate-20261201T072000Z.json"
    s3.put_object(Bucket="reports", Key=key, Body=json.dumps(body).encode())
    got_key, got = reporter.newest_estate(s3, "reports")
    assert got_key == key and got["created_at"] == "2026-12-01T07:20:00Z" and got["total_monthly_usd"] == 0.096
    assert got["price_table_date"] == prices.PRICE_DATE
    rec = reporter.recovery({}, got_key, got)
    assert rec["available"] and rec["rate_pct"] == 0.0 and rec["estate_monthly_usd"] == 0.1


def test_run_skips_a_region_without_the_stack_and_writes_one_file(estate_aws, monkeypatch):
    ec2, rds, s3, _cfn = estate_aws
    s3.create_bucket(Bucket="reports", CreateBucketConfiguration={"LocationConstraint": SG})
    v = _volume(ec2, "S2")
    monkeypatch.setattr(estate, "stack_resources",
                        lambda cfn, name: [("S2Volume", "AWS::EC2::Volume", v)]
                        if cfn.meta.region_name == SG else None)
    monkeypatch.setattr(estate, "reports_bucket", lambda cfn: "reports")
    lines = []
    body, key = estate.run(boto3.session.Session(), NOW, dry_run=False, out=lines.append)
    assert body["regions"] == [SG] and key.startswith("costs/estate/")
    assert any("us-east-1: no finops-scenarios stack" in ln for ln in lines)
    assert [o["Key"] for o in s3.list_objects_v2(Bucket="reports")["Contents"]] == [key]


def test_dry_run_writes_nothing(estate_aws, monkeypatch):
    ec2, rds, s3, _cfn = estate_aws
    v = _volume(ec2, "S2")
    monkeypatch.setattr(estate, "stack_resources",
                        lambda cfn, name: [("S2Volume", "AWS::EC2::Volume", v)] if cfn.meta.region_name == SG else None)
    body, key = estate.run(boto3.session.Session(), NOW, dry_run=True, out=lambda _l: None)
    assert key is None and body["total_monthly_usd"] == 0.096


def test_run_with_no_scenario_stacks_is_an_error(estate_aws, monkeypatch):
    monkeypatch.setattr(estate, "stack_resources", lambda cfn, name: None)
    with pytest.raises(estate.EstateError, match="no finops-scenarios resources"):
        estate.run(boto3.session.Session(), NOW, dry_run=True, out=lambda _l: None)


def test_stack_resources_reads_the_stack_or_returns_none_when_missing():
    # botocore Stubber, not moto: moto's CloudFormation needs optional extras
    # that requirements-dev.txt does not pin.
    from botocore.stub import Stubber
    cfn = boto3.client("cloudformation", region_name=SG)
    with Stubber(cfn) as stub:
        stub.add_response("describe_stack_resources", {"StackResources": [
            {"LogicalResourceId": "S2Volume", "ResourceType": "AWS::EC2::Volume", "PhysicalResourceId": "vol-1",
             "ResourceStatus": "CREATE_COMPLETE", "Timestamp": NOW}]}, {"StackName": "finops-scenarios"})
        stub.add_client_error("describe_stack_resources", service_error_code="ValidationError",
                              service_message="Stack with id finops-scenarios does not exist")
        assert estate.stack_resources(cfn, "finops-scenarios") == [("S2Volume", "AWS::EC2::Volume", "vol-1")]
        assert estate.stack_resources(cfn, "finops-scenarios") is None
