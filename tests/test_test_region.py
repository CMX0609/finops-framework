"""us-east-1 clean-deploy test configuration, Step 4.6 (design document 14.6).

The deploy and teardown themselves are checked live (they need AWS); these
tests pin the settings so a later edit can't quietly change them."""
import shlex
import tomllib

from conftest import REPO

TEST_REGION = "us-east-1"
HOME_REGION = "ap-southeast-1"


def config():
    return tomllib.loads((REPO / "samconfig.toml").read_text(encoding="utf-8"))


def overrides(section):
    text = config()[section]["deploy"]["parameters"]["parameter_overrides"]
    return dict(pair.split("=", 1) for pair in shlex.split(text))


def test_test_sections_target_us_east_1_and_the_same_stack_names():
    c = config()
    for env, stack, template in (("test-foundation", "finops-foundation", "foundation.yaml"),
                                 ("test-framework", "finops-framework", "template.yaml")):
        p = c[env]["deploy"]["parameters"]
        assert (p["region"], p["stack_name"], p["template_file"]) == (TEST_REGION, stack, template)
        assert p["resolve_s3"] is False                       # no SAM-managed bucket left in us-east-1
        assert p["tags"] == c[env.removeprefix("test-")]["deploy"]["parameters"]["tags"]


def test_test_foundation_has_no_account_wide_items_and_deletable_audit_records():
    o = overrides("test-foundation")
    assert o == {"AlertEmail": overrides("foundation")["AlertEmail"],
                 "ApproverEmail": overrides("foundation")["ApproverEmail"],
                 "CreateAccountWide": "false", "CreateAnomalyMonitor": "false",
                 "CreateConfigRecorder": "false", "CreateDashboard": "false",
                 "ProtectAuditRecords": "false", "EnableSlack": "false"}
    assert "s3_bucket" not in config()["test-foundation"]["deploy"]["parameters"]


def test_test_framework_is_dry_run_scanning_only_us_east_1():
    o = overrides("test-framework")
    assert o["Mode"] == "DRY_RUN" and o["ScanRegions"] == TEST_REGION
    assert o["EnableSlack"] == "false" and o["SafetyProfile"] == "LAB" and o["Profile"] == "TEST"
    assert o["FoundationStackName"] == "finops-foundation"
    assert "AllowAutoDestructive" not in o                     # template default false
    p = config()["test-framework"]["deploy"]["parameters"]
    assert p["s3_bucket"].startswith("finops-reports-") and p["s3_bucket"].endswith(f"-{TEST_REGION}")
    assert p["s3_prefix"] == "sam-artifacts"


def test_home_sections_still_target_the_home_region():
    c = config()
    for env in ("foundation", "framework"):
        assert c[env]["deploy"]["parameters"]["region"] == HOME_REGION
    assert overrides("foundation")["CreateAccountWide"] == "true"


def test_deploy_script_switches_sections_and_region_only_with_the_flag():
    script = (REPO / "deploy.sh").read_text(encoding="utf-8")
    assert 'REGION="ap-southeast-1"' in script and 'CONFIG_PREFIX=""' in script
    assert '--test-region) TEST_REGION=true' in script
    assert 'REGION="us-east-1"' in script and 'CONFIG_PREFIX="test-"' in script
    assert '--config-env "${CONFIG_PREFIX}foundation"' in script
    assert '--config-env "${CONFIG_PREFIX}framework"' in script
    assert "delete-stack" not in script and "delete-bucket" not in script      # deploy.sh never deletes


def test_deploy_script_stops_on_compiled_python_in_the_layer():
    script = (REPO / "deploy.sh").read_text(encoding="utf-8")       # open issue 27
    check = script.index("find layers/common")
    assert script.index("__pycache__", check) and check < script.index("Deploying $FOUNDATION_STACK")
    assert "rm -r" not in script.replace('Remove it first: rm -r', '')    # tells, never deletes


def test_teardown_test_region_refuses_the_home_region_and_account_wide_foundations():
    script = (REPO / "teardown-test-region.sh").read_text(encoding="utf-8")
    assert 'HOME_REGION="ap-southeast-1"' in script
    assert 'Refusing to tear down $HOME_REGION' in script
    assert '[[ "$ACCOUNT_WIDE" == "false" ]]' in script         # anything but an explicit false refuses
    assert "--force-delete-without-recovery" in script
    for name in ("finops-audit-$ACCOUNT-$REGION", "finops-reports-$ACCOUNT-$REGION",
                 "finops-resource-state", "finops/approval-signing-key", "finops/slack-webhook"):
        assert name in script
    # Git Bash must not turn /aws/lambda/finops- into a Windows path (Step 4.6b sweep showed "?")
    assert "export MSYS_NO_PATHCONV=1" in script and script.index("MSYS_NO_PATHCONV") < script.index("--log-group-name-prefix")
    # Windows AWS CLI can't open Git Bash's /tmp inside file:// (Step 4.6b): relative batch file only
    assert "$(mktemp)" not in script and 'BATCH="teardown-delete-batch.json"' in script
    assert '--delete "file://$batch"' in script
    # framework before foundation: the framework imports the foundation's exports
    assert script.index('for stack in "$FRAMEWORK_STACK" "$FOUNDATION_STACK"') > 0
