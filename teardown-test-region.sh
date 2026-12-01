#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# teardown-test-region.sh <region> - remove a test-region deployment
# completely (Plan 6.0_Final, global conventions and the Phase 4 us-east-1
# clean-deploy test; design document 14.6).
#
#   1. deletes finops-framework, then finops-foundation, in <region>;
#   2. deletes what DeletionPolicy Retain kept: the audit and reports buckets
#      (every object version and delete marker first), the state table, and
#      the signing-key secret (and the Slack secret, if one exists) with
#      --force-delete-without-recovery;
#   3. sweeps the region for anything finops left and prints the counts.
#
# Refuses ap-southeast-1 (the home region), and refuses any region whose
# foundation stack was deployed with CreateAccountWide=true. Resource names
# are the fixed ones the templates use, so a re-run still works after the
# stacks are gone. Lists what it will delete and asks y/N first, because none
# of it can be undone (TEARDOWN_CONFIRM=false skips the prompt).
# Scenario resources are not touched: ./teardown-scenarios.sh removes those.
#
# Usage (Git Bash, repository root, after `aws sso login`):
#   ./teardown-test-region.sh us-east-1
# ---------------------------------------------------------------------------
set -euo pipefail

# Git Bash rewrites any argument starting with / into a Windows path before
# running a native program, so the sweep's /aws/lambda/finops- prefix reached
# the AWS CLI as C:/Program Files/Git/aws/... (Step 4.6b). Nothing here is a
# local file path that needs converting; elsewhere this variable is ignored.
export MSYS_NO_PATHCONV=1

cd "$(dirname "$0")"

HOME_REGION="ap-southeast-1"
FOUNDATION_STACK="finops-foundation"
FRAMEWORK_STACK="finops-framework"
CONFIRM="${TEARDOWN_CONFIRM:-true}"

log() { printf '\n==> %s\n' "$*"; }
die() { printf '\nERROR: %s\n' "$*" >&2; exit 1; }

REGION="${1:-}"
[[ -n "$REGION" ]] || die "Usage: ./teardown-test-region.sh <region>   (for example us-east-1)"
[[ "$REGION" =~ ^[a-z]{2}(-[a-z]+)+-[0-9]$ ]] || die "'$REGION' is not a region name."
[[ "$REGION" != "$HOME_REGION" ]] || die "Refusing to tear down $HOME_REGION: it is the home region."

command -v aws >/dev/null 2>&1 || die "AWS CLI not found on PATH."
awsr() { aws "$@" --region "$REGION" --output text | tr -d '\r'; }

log "Checking AWS session (profile: ${AWS_PROFILE:-default})"
ACCOUNT="$(awsr sts get-caller-identity --query Account)" || die "No valid AWS session. Run: aws sso login"
echo "Account $ACCOUNT, region $REGION"

stack_status() {
  awsr cloudformation describe-stacks --stack-name "$1" --query 'Stacks[0].StackStatus' 2>/dev/null || echo NONE
}

# ---------- Safety: never a foundation that holds account-wide items ----------
FOUNDATION_STATUS="$(stack_status "$FOUNDATION_STACK")"
if [[ "$FOUNDATION_STATUS" != NONE ]]; then
  ACCOUNT_WIDE="$(awsr cloudformation describe-stacks --stack-name "$FOUNDATION_STACK" \
    --query "Stacks[0].Parameters[?ParameterKey=='CreateAccountWide'].ParameterValue")"
  [[ "$ACCOUNT_WIDE" == "false" ]] \
    || die "$FOUNDATION_STACK in $REGION has CreateAccountWide=$ACCOUNT_WIDE: it holds account-wide items. Refusing."
fi

AUDIT_BUCKET="finops-audit-$ACCOUNT-$REGION"
REPORTS_BUCKET="finops-reports-$ACCOUNT-$REGION"
STATE_TABLE="finops-resource-state"
SECRETS=("finops/approval-signing-key" "finops/slack-webhook")

log "This will permanently delete, in $REGION:"
echo "  stacks:  $FRAMEWORK_STACK ($(stack_status "$FRAMEWORK_STACK")), $FOUNDATION_STACK ($FOUNDATION_STATUS)"
echo "  buckets: $AUDIT_BUCKET, $REPORTS_BUCKET (every object version)"
echo "  table:   $STATE_TABLE"
echo "  secrets: ${SECRETS[*]} (no recovery window)"
if [[ "$CONFIRM" == true ]]; then
  read -rp "Type the region name to confirm ($REGION): " answer
  [[ "$answer" == "$REGION" ]] || die "Not confirmed. Nothing deleted."
fi

# ---------- 1. Stacks, framework first (it imports the foundation's exports) ----------
for stack in "$FRAMEWORK_STACK" "$FOUNDATION_STACK"; do
  if [[ "$(stack_status "$stack")" == NONE ]]; then
    echo "$stack: not present"
    continue
  fi
  log "Deleting $stack"
  aws cloudformation delete-stack --region "$REGION" --stack-name "$stack"
  aws cloudformation wait stack-delete-complete --region "$REGION" --stack-name "$stack" \
    || die "$stack did not delete ($(stack_status "$stack")). Check its events, then run this script again."
  echo "$stack: deleted"
done

# ---------- 2. What Retain kept ----------
# Each batch goes through a file in the repository folder, passed with a
# relative file:// path as deploy.sh does for its templates: the AWS CLI on
# Windows is a native program and cannot open Git Bash's /tmp (a mktemp
# path inside file:// is not converted). /*.json is in .gitignore.
BATCH="teardown-delete-batch.json"
trap 'rm -f "$BATCH"' EXIT

empty_and_delete_bucket() {
  local bucket="$1" batch="$BATCH" count
  if ! aws s3api head-bucket --bucket "$bucket" --region "$REGION" >/dev/null 2>&1; then
    echo "$bucket: not present"
    return
  fi
  log "Emptying $bucket (every version and delete marker)"
  while true; do
    aws s3api list-object-versions --bucket "$bucket" --region "$REGION" --max-items 1000 \
      --query '{Objects: [Versions, DeleteMarkers][][].{Key: Key, VersionId: VersionId}, Quiet: `true`}' \
      --output json | tr -d '\r' > "$batch"
    count="$(grep -c '"VersionId"' "$batch" || true)"
    [[ "$count" -gt 0 ]] || break
    aws s3api delete-objects --bucket "$bucket" --region "$REGION" --delete "file://$batch" >/dev/null
    echo "  deleted $count object version(s)"
  done
  aws s3api delete-bucket --bucket "$bucket" --region "$REGION"
  echo "$bucket: deleted"
}
empty_and_delete_bucket "$AUDIT_BUCKET"
empty_and_delete_bucket "$REPORTS_BUCKET"

if awsr dynamodb describe-table --table-name "$STATE_TABLE" --query 'Table.TableName' >/dev/null 2>&1; then
  log "Deleting table $STATE_TABLE"
  aws dynamodb delete-table --region "$REGION" --table-name "$STATE_TABLE" >/dev/null
  aws dynamodb wait table-not-exists --region "$REGION" --table-name "$STATE_TABLE"
  echo "$STATE_TABLE: deleted"
else
  echo "$STATE_TABLE: not present"
fi

for secret in "${SECRETS[@]}"; do
  if awsr secretsmanager describe-secret --secret-id "$secret" --query Name >/dev/null 2>&1; then
    aws secretsmanager delete-secret --region "$REGION" --secret-id "$secret" \
      --force-delete-without-recovery >/dev/null
    echo "$secret: deleted (no recovery window)"
  else
    echo "$secret: not present"
  fi
done

# ---------- 3. Sweep: anything finops left in the region ----------
log "Sweep of $REGION for anything finops"
# Count names in a text-output listing. Text output puts a flat list on one
# line separated by tabs, so split on tabs; "None" is an empty result. A
# failed call prints "?" and counts as not clean.
n() {
  local out
  if ! out="$("$@" 2>/dev/null | tr -d '\r')"; then printf '?'; return; fi
  printf '%s\n' "$out" | tr '\t' '\n' | grep -v '^None$' | grep -c . || true
}
LEFT=0
report() {
  local what="$1" count="$2"
  printf '  %-34s %s\n' "$what" "$count"
  [[ "$count" == 0 ]] || LEFT=1
}
report "CloudFormation stacks finops-*" "$(n aws cloudformation list-stacks --region "$REGION" --output text \
  --query "StackSummaries[?starts_with(StackName,'finops-') && StackName!='finops-scenarios' && StackStatus!='DELETE_COMPLETE'].StackName")"
report "Lambda functions finops-*" "$(n aws lambda list-functions --region "$REGION" --output text \
  --query "Functions[?starts_with(FunctionName,'finops-')].FunctionName")"
report "Lambda layers finops-*" "$(n aws lambda list-layers --region "$REGION" --output text \
  --query "Layers[?starts_with(LayerName,'finops-')].LayerName")"
report "DynamoDB tables finops-*" "$(n aws dynamodb list-tables --region "$REGION" --output text \
  --query "TableNames[?starts_with(@,'finops-')]")"
report "S3 buckets finops-*-$REGION" "$(n aws s3api list-buckets --output text \
  --query "Buckets[?starts_with(Name,'finops-') && ends_with(Name,'-$REGION')].Name")"
report "Secrets finops/*" "$(n aws secretsmanager list-secrets --region "$REGION" --output text \
  --query "SecretList[?starts_with(Name,'finops/')].Name")"
report "SNS topics finops-*" "$(n aws sns list-topics --region "$REGION" --output text \
  --query "Topics[?contains(TopicArn,':finops-')].TopicArn")"
report "Log groups /aws/lambda/finops-*" "$(n aws logs describe-log-groups --region "$REGION" --output text \
  --log-group-name-prefix /aws/lambda/finops- --query "logGroups[].logGroupName")"
report "CloudWatch alarms finops-*" "$(n aws cloudwatch describe-alarms --region "$REGION" --output text \
  --alarm-name-prefix finops- --query "MetricAlarms[].AlarmName")"
report "Scheduler schedules finops-*" "$(n aws scheduler list-schedules --region "$REGION" --output text \
  --name-prefix finops- --query "Schedules[].Name")"
[[ "$LEFT" == 0 ]] || die "Something finops is still in $REGION (see above)."
echo "Nothing finops left in $REGION (scenario resources, if any, are removed by ./teardown-scenarios.sh)."
