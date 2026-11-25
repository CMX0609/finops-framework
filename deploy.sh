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
#
# Phase notes:
#   W11 (EnableSlack): the Slack webhook will reach this script only through
#   the SLACK_WEBHOOK_URL environment variable. When it is unset, the value
#   already in finops/slack-webhook is passed back. Added with the
#   SlackWebhookUrl parameter; foundation.yaml has no such parameter yet.
#   Phase 4: region and test-deployment overrides for the us-east-1
#   clean-deploy test are added when that test is built.
# ---------------------------------------------------------------------------
set -euo pipefail

cd "$(dirname "$0")"

REGION="ap-southeast-1"
FOUNDATION_STACK="finops-foundation"
FRAMEWORK_STACK="finops-framework"
CONFIRM="${DEPLOY_CONFIRM:-false}"

log() { printf '\n==> %s\n' "$*"; }
die() { printf '\nERROR: %s\n' "$*" >&2; exit 1; }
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

for f in samconfig.toml foundation.yaml template.yaml; do
  [[ -f "$f" ]] || die "$f not found. Run from the repository root."
done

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
"$SAM" deploy --config-env foundation "${DEPLOY_FLAGS[@]}"

log "Deploying $FRAMEWORK_STACK"
"$SAM" deploy --config-env framework "${DEPLOY_FLAGS[@]}"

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

log "Done."
