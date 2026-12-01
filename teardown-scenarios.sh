#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# teardown-scenarios.sh - end of every test session (Plan 6.0_Final cost
# control plan and global conventions; design document 14.6).
#
#   1. deletes the finops-scenarios stack in ap-southeast-1 and us-east-1 and
#      waits for both. The S4 database has DeletionPolicy Delete, so the stack
#      itself leaves no snapshot. A resource the framework already removed
#      (a deleted volume, a released address) counts as deleted;
#   2. lists every EBS snapshot and manual RDS snapshot tagged
#      finops-test=true in both regions (the remediator's S2 snapshot and the
#      S4e final snapshot), so their IDs can be copied as evidence, then asks
#      y/N before deleting them;
#   3. checks that no scenario stack or finops-test=true snapshot is left.
#
# Usage (Git Bash, repository root, after `aws sso login`):
#   ./teardown-scenarios.sh                         ask before deleting snapshots
#   TEARDOWN_CONFIRM=false ./teardown-scenarios.sh  delete without asking
#
# Touches only the finops-scenarios stacks and snapshots tagged
# finops-test=true. Never the framework or foundation stacks.
# ---------------------------------------------------------------------------
set -euo pipefail

cd "$(dirname "$0")"

REGIONS=("ap-southeast-1" "us-east-1")
STACK="finops-scenarios"
CONFIRM="${TEARDOWN_CONFIRM:-true}"
FAILED=0

log() { printf '\n==> %s\n' "$*"; }
die() { printf '\nERROR: %s\n' "$*" >&2; exit 1; }
awsr() { local region="$1"; shift; aws "$@" --region "$region" --output text | tr -d '\r'; }

command -v aws >/dev/null 2>&1 || die "AWS CLI not found on PATH."
log "Checking AWS session (profile: ${AWS_PROFILE:-default})"
awsr "${REGIONS[0]}" sts get-caller-identity --query Arn || die "No valid AWS session. Run: aws sso login"

stack_status() {
  awsr "$1" cloudformation describe-stacks --stack-name "$STACK" --query 'Stacks[0].StackStatus' 2>/dev/null || echo NONE
}

# ---------- 1. Stacks ----------
DELETING=()
for region in "${REGIONS[@]}"; do
  status="$(stack_status "$region")"
  if [[ "$status" == NONE ]]; then
    echo "$region: no $STACK stack"
  else
    log "Deleting $STACK in $region (was $status)"
    aws cloudformation delete-stack --region "$region" --stack-name "$STACK"
    DELETING+=("$region")
  fi
done
for region in "${DELETING[@]}"; do
  log "Waiting for $STACK in $region to finish deleting"
  if aws cloudformation wait stack-delete-complete --region "$region" --stack-name "$STACK"; then
    echo "$region: deleted"
  else
    echo "$region: delete did not complete ($(stack_status "$region")). Recent failures:"
    aws cloudformation describe-stack-events --region "$region" --stack-name "$STACK" \
      --query "StackEvents[?ResourceStatus=='DELETE_FAILED'].[LogicalResourceId,ResourceStatusReason]" \
      --output table || true
    FAILED=1
  fi
done

# ---------- 2. Snapshots tagged finops-test=true ----------
list_ebs() {
  awsr "$1" ec2 describe-snapshots --owner-ids self --filters Name=tag:finops-test,Values=true \
    --query 'Snapshots[].[SnapshotId,VolumeId,State,StartTime]'
}
list_rds() {
  awsr "$1" rds describe-db-snapshots --snapshot-type manual \
    --query "DBSnapshots[?TagList[?Key=='finops-test' && Value=='true']].[DBSnapshotIdentifier,DBInstanceIdentifier,Status,SnapshotCreateTime]"
}

log "Snapshots tagged finops-test=true (copy any IDs needed as evidence now)"
FOUND=0
declare -A EBS RDS
for region in "${REGIONS[@]}"; do
  EBS[$region]="$(list_ebs "$region")"
  RDS[$region]="$(list_rds "$region")"
  [[ -n "${EBS[$region]}" ]] && { printf '%s EBS:\n%s\n' "$region" "${EBS[$region]}"; FOUND=1; }
  [[ -n "${RDS[$region]}" ]] && { printf '%s RDS:\n%s\n' "$region" "${RDS[$region]}"; FOUND=1; }
done

if [[ "$FOUND" == 0 ]]; then
  echo "None."
else
  if [[ "$CONFIRM" == true ]]; then
    read -rp "Delete every snapshot listed above? [y/N]: " answer
    [[ "$answer" =~ ^[Yy]$ ]] || { echo "Snapshots kept. Run this script again to delete them."; exit 1; }
  fi
  for region in "${REGIONS[@]}"; do
    while read -r id _ state _; do
      [[ -z "$id" ]] && continue
      if aws ec2 delete-snapshot --region "$region" --snapshot-id "$id"; then
        echo "deleted EBS $id ($region)"
      else
        echo "could not delete EBS $id ($region, state $state): run this script again later"; FAILED=1
      fi
    done <<< "${EBS[$region]}"
    while read -r id _ status _; do
      [[ -z "$id" ]] && continue
      if [[ "$status" != available ]]; then
        echo "RDS $id ($region) is $status, not available yet: run this script again later"; FAILED=1; continue
      fi
      if aws rds delete-db-snapshot --region "$region" --db-snapshot-identifier "$id" >/dev/null; then
        echo "deleted RDS $id ($region)"
      else
        echo "could not delete RDS $id ($region)"; FAILED=1
      fi
    done <<< "${RDS[$region]}"
  done
fi

# ---------- 3. Final check ----------
log "Final check"
for region in "${REGIONS[@]}"; do
  printf '%s: stack %s, EBS snapshots %s, RDS snapshots %s\n' "$region" "$(stack_status "$region")" \
    "$(list_ebs "$region" | grep -c . || true)" "$(list_rds "$region" | grep -c . || true)"
done
[[ "$FAILED" == 0 ]] || die "Teardown incomplete (see above)."
echo "Teardown complete: no $STACK stack and no finops-test=true snapshot left. (RDS snapshot deletion can take a few minutes to show.)"
