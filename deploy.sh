#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# deploy.sh - one-command deployment of the FinOps framework (R10).
# Plan 6.0_Final, global conventions:
#   * deploys finops-foundation first, then finops-framework, because the
#     framework imports the foundation's exports;
#   * never deletes anything (no delete call anywhere in this script);
#   * reads every setting from samconfig.toml, which holds no secret values.
#
# Usage (Git Bash, repository root, after `aws sso login`):
#   ./deploy.sh                      deploy both stacks, no prompts
#   DEPLOY_CONFIRM=true ./deploy.sh  show each changeset and ask y/N first
#   ./deploy.sh --test-region        the us-east-1 clean-deploy test (below)
#
# Slack webhook (W11, design document 13.12). The URL is a credential and
# reaches this script only through SLACK_WEBHOOK_URL. To set or change it:
#   read -rsp "Slack webhook URL: " SLACK_WEBHOOK_URL; echo
#   export SLACK_WEBHOOK_URL; DEPLOY_CONFIRM=true ./deploy.sh
#   unset SLACK_WEBHOOK_URL
# Set: its format is checked without printing it, and it is passed as the
# NoEcho SlackWebhookUrl parameter on top of samconfig.toml's own foundation
# parameter_overrides (a command-line --parameter-overrides replaces
# samconfig's whole string, so those pairs are read from the file and repeated,
# one Key=Value argument each).
# Unset: plain sam deploy. SAM sends UsePreviousValue=true for every template
# parameter missing from parameter_overrides, so the value already in
# finops/slack-webhook is passed back unchanged. This script never reads the
# secret. A first deploy with EnableSlack=true needs the variable; without it
# the foundation's SlackWebhookRequired rule stops the deploy.
#
# Dashboard page (Phase 4, Step 4.4, design document 14.4): when the
# foundation has a dashboard distribution (CreateDashboard=true), the three
# files in dashboard/ are copied to dashboard/ in the reports bucket after
# both stacks deploy. Only those three keys are written; data.json belongs to
# finops-reporter and is never touched, and nothing is deleted.
#
# us-east-1 clean-deploy test (Phase 4, Step 4.6, design document 14.6):
# --test-region deploys with samconfig.toml's [test-foundation] and
# [test-framework] sections instead of [foundation] and [framework]: region
# us-east-1, no account-wide items, no Config recorder, no dashboard, audit
# records deletable, no Slack, DRY_RUN, ScanRegions=us-east-1. The home
# sections are never read in this mode. SLACK_WEBHOOK_URL is refused.
# Removed with ./teardown-test-region.sh us-east-1.
# ---------------------------------------------------------------------------
set -euo pipefail

cd "$(dirname "$0")"

REGION="ap-southeast-1"
FOUNDATION_STACK="finops-foundation"
FRAMEWORK_STACK="finops-framework"
CONFIRM="${DEPLOY_CONFIRM:-false}"
CONFIG_PREFIX=""          # samconfig.toml sections: foundation / framework
TEST_REGION=false

log() { printf '\n==> %s\n' "$*"; }
die() { printf '\nERROR: %s\n' "$*" >&2; exit 1; }

for arg in "$@"; do
  case "$arg" in
    --test-region) TEST_REGION=true ;;
    *) die "Unknown option: $arg (the only option is --test-region)" ;;
  esac
done
if [[ "$TEST_REGION" == true ]]; then
  REGION="us-east-1"
  CONFIG_PREFIX="test-"   # samconfig.toml sections: test-foundation / test-framework
  [[ -z "${SLACK_WEBHOOK_URL:-}" ]] || die "SLACK_WEBHOOK_URL is set: the test deployment has no Slack. Unset it first."
  printf '\n==> TEST DEPLOYMENT in %s (samconfig.toml [test-foundation] and [test-framework])\n' "$REGION"
fi
# aws.exe on Windows can end lines with CR; strip it before comparing values.
awsq() { aws "$@" --region "$REGION" --output text | tr -d '\r'; }

# ---------- Pre-checks ----------
# The SAM CLI Windows installer provides sam.cmd, which Git Bash may only
# find with its extension.
if command -v sam >/dev/null 2>&1; then
  SAM=sam
elif command -v sam.cmd >/dev/null 2>&1; then
  SAM=sam.cmd
else
  die "AWS SAM CLI not found on PATH."
fi
command -v aws >/dev/null 2>&1 || die "AWS CLI not found on PATH."

for f in samconfig.toml foundation.yaml template.yaml dashboard/index.html dashboard/app.js dashboard/chart.umd.min.js; do
  [[ -f "$f" ]] || die "$f not found. Run from the repository root."
done

# sam deploy zips layers/common as it is, so compiled Python left there by a
# local run would publish a new layer version with no source change (open
# issue 27). Checked, never deleted: this script deletes nothing.
if [[ -n "$(find layers/common \( -name '__pycache__' -o -name '*.pyc' \) -print -quit)" ]]; then
  die "Compiled Python found under layers/common. Remove it first: rm -r layers/common/python/finops_common/__pycache__"
fi

log "Checking AWS session (profile: ${AWS_PROFILE:-default})"
CALLER="$(awsq sts get-caller-identity --query Arn)" \
  || die "No valid AWS session. Run: aws sso login"
echo "$CALLER"

log "Checking samconfig.toml holds no secret values"
# Comment lines are skipped, so "No secret values in this file" doesn't match.
if grep -vE '^[[:space:]]*#' samconfig.toml \
   | grep -nEi 'hooks\.slack\.com|SlackWebhookUrl|aws_secret_access_key|AKIA[0-9A-Z]{16}|password'; then
  die "samconfig.toml appears to hold a secret value. Remove it before deploying."
fi
echo "No secret values found."

# ---------- Slack webhook (W11) ----------
FOUNDATION_ARGS=()
if [[ "$TEST_REGION" == true ]]; then
  log "Test deployment: no Slack webhook (EnableSlack=false)"
elif [[ -n "${SLACK_WEBHOOK_URL:-}" ]]; then
  log "SLACK_WEBHOOK_URL is set (value not shown)"
  [[ "$SLACK_WEBHOOK_URL" =~ ^https://hooks\.slack\.com/services/[A-Za-z0-9/_-]+$ ]] \
    || die "SLACK_WEBHOOK_URL is not a Slack incoming-webhook URL (https://hooks.slack.com/services/...). Value not shown."
  PY=""
  for candidate in python python3 "py -3"; do
    # shellcheck disable=SC2086 # "py -3" is a command and an argument
    if $candidate -c "import tomllib" >/dev/null 2>&1; then PY="$candidate"; break; fi
  done
  [[ -n "$PY" ]] || die "Python 3.11 or later (tomllib) is needed to read samconfig.toml."
  # One Key=Value argument per parameter. On Windows, Git Bash runs SAM through
  # sam.cmd (cmd.exe). Git Bash quotes any argument holding a space, a quote or a
  # carriage return, and cmd.exe then splits "C:\Program Files" at the space
  # ("'C:\Program' is not recognized"). So no argument may contain any of them:
  # Python writes raw bytes (its Windows text output ends lines with \r\n), tr
  # removes any \r left, and each pair is checked before SAM runs. SAM's
  # --parameter-overrides takes several values, one per argument.
  # shellcheck disable=SC2086
  PAIRS_TEXT="$($PY -c 'import re, shlex, sys, tomllib
with open("samconfig.toml", "rb") as f:
    text = tomllib.load(f)["foundation"]["deploy"]["parameters"]["parameter_overrides"]
pairs = shlex.split(text)
for pair in pairs:
    key, sep, value = pair.partition("=")
    if not (sep and re.fullmatch(r"[A-Za-z0-9]+", key) and re.fullmatch(r"[A-Za-z0-9@._:/+-]+", value)):
        sys.exit("samconfig.toml [foundation] parameter_overrides: cannot pass " + (key or "?") + " safely as one argument")
sys.stdout.buffer.write("\n".join(pairs).encode("ascii"))')" \
    || die "Could not read [foundation] parameter_overrides from samconfig.toml."
  mapfile -t PAIRS < <(printf '%s\n' "$PAIRS_TEXT" | tr -d '\r')
  [[ ${#PAIRS[@]} -gt 0 && -n "${PAIRS[0]}" ]] || die "samconfig.toml [foundation] parameter_overrides is empty."
  for pair in "${PAIRS[@]}"; do
    [[ "$pair" =~ ^[A-Za-z0-9]+=[A-Za-z0-9@._:/+-]+$ ]] \
      || die "samconfig.toml [foundation] parameter_overrides: ${pair%%=*} is not a plain Key=Value argument."
  done
  FOUNDATION_ARGS=(--parameter-overrides "${PAIRS[@]}" "SlackWebhookUrl=$SLACK_WEBHOOK_URL")
  echo "Foundation parameters: samconfig.toml [foundation] plus SlackWebhookUrl (NoEcho)."
else
  log "SLACK_WEBHOOK_URL is not set: any stored Slack webhook is kept unchanged"
fi

log "Validating templates"
awsq cloudformation validate-template --template-body file://foundation.yaml \
  --query Description >/dev/null && echo "foundation.yaml: valid"
"$SAM" validate --template-file template.yaml --region "$REGION"

DEPLOY_FLAGS=(--no-fail-on-empty-changeset)
if [[ "$CONFIRM" == "true" ]]; then
  DEPLOY_FLAGS+=(--confirm-changeset)
else
  DEPLOY_FLAGS+=(--no-confirm-changeset)
fi

# ---------- Deploy, foundation first ----------
log "Deploying $FOUNDATION_STACK"
# No MSYS2_ARG_CONV_EXCL / MSYS_NO_PATHCONV: not needed, because Git Bash passes
# the ARN and URL values to SAM unchanged (Step 3.8b, checked with --debug).
"$SAM" deploy --config-env "${CONFIG_PREFIX}foundation" "${DEPLOY_FLAGS[@]}" "${FOUNDATION_ARGS[@]}"

log "Deploying $FRAMEWORK_STACK"
"$SAM" deploy --config-env "${CONFIG_PREFIX}framework" "${DEPLOY_FLAGS[@]}"

# ---------- Dashboard page (Step 4.4) ----------
DIST_ID="$(awsq cloudformation describe-stacks --stack-name "$FOUNDATION_STACK" \
  --query "Stacks[0].Outputs[?OutputKey=='DashboardDistributionId'].OutputValue")"
if [[ -n "$DIST_ID" && "$DIST_ID" != "None" ]]; then
  REPORTS_BUCKET="$(awsq cloudformation describe-stacks --stack-name "$FOUNDATION_STACK" \
    --query "Stacks[0].Outputs[?OutputKey=='ReportsBucketName'].OutputValue")"
  DASHBOARD_URL="$(awsq cloudformation describe-stacks --stack-name "$FOUNDATION_STACK" \
    --query "Stacks[0].Outputs[?OutputKey=='DashboardUrl'].OutputValue")"
  [[ -n "$REPORTS_BUCKET" && "$REPORTS_BUCKET" != "None" ]] || die "No ReportsBucketName output on $FOUNDATION_STACK."
  log "Uploading the dashboard page to s3://$REPORTS_BUCKET/dashboard/"
  # index.html and app.js: CloudFront and browsers keep them 5 minutes, so a
  # new page shows within 5 minutes of a deploy. Chart.js is a pinned copy
  # (version in the file's banner and in design document 14.4): 1 day.
  aws s3 cp dashboard/index.html "s3://$REPORTS_BUCKET/dashboard/index.html" --region "$REGION" \
    --content-type "text/html; charset=utf-8" --cache-control "max-age=300" --only-show-errors
  aws s3 cp dashboard/app.js "s3://$REPORTS_BUCKET/dashboard/app.js" --region "$REGION" \
    --content-type "text/javascript; charset=utf-8" --cache-control "max-age=300" --only-show-errors
  aws s3 cp dashboard/chart.umd.min.js "s3://$REPORTS_BUCKET/dashboard/chart.umd.min.js" --region "$REGION" \
    --content-type "text/javascript; charset=utf-8" --cache-control "max-age=86400" --only-show-errors
  echo "Dashboard: $DASHBOARD_URL"
else
  log "No dashboard distribution (CreateDashboard=false): dashboard page not uploaded"
fi

# ---------- Summary ----------
log "Stack status"
for s in "$FOUNDATION_STACK" "$FRAMEWORK_STACK"; do
  printf '%-20s %s\n' "$s" "$(awsq cloudformation describe-stacks --stack-name "$s" --query 'Stacks[0].StackStatus')"
done
printf '%-20s %s\n' "SafetyProfile" \
  "$(awsq cloudformation describe-stacks --stack-name "$FRAMEWORK_STACK" \
      --query "Stacks[0].Outputs[?OutputKey=='SafetyProfileDeployed'].OutputValue")"

# SNS needs every new email subscription confirmed once (the only manual
# step R10 allows). Confirm with:
#   aws sns confirm-subscription --topic-arn <arn> --token <token> --authenticate-on-unsubscribe true
for OUT in AlertsTopicArn ApprovalsTopicArn; do
  TOPIC_ARN="$(awsq cloudformation describe-stacks --stack-name "$FOUNDATION_STACK" \
    --query "Stacks[0].Outputs[?OutputKey=='$OUT'].OutputValue")"
  [[ -n "$TOPIC_ARN" && "$TOPIC_ARN" != "None" ]] || continue
  TOPIC_NAME="${TOPIC_ARN##*:}"
  log "Checking email subscriptions on $TOPIC_NAME"
  PENDING="$(awsq sns list-subscriptions-by-topic --topic-arn "$TOPIC_ARN" \
    --query "length(Subscriptions[?SubscriptionArn=='PendingConfirmation'])")"
  if [[ "$PENDING" != "0" ]]; then
    echo "WARNING: $PENDING subscription(s) on $TOPIC_NAME awaiting confirmation."
    echo "Confirm through the CLI with the token from the email, never by clicking the link."
  else
    echo "All $TOPIC_NAME subscriptions confirmed."
  fi
done

if [[ "$TEST_REGION" == true ]]; then
  log "Test deployment in $REGION. Remove it with: ./teardown-test-region.sh $REGION"
fi

log "Done."
