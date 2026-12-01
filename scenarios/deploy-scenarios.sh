#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# scenarios/deploy-scenarios.sh - deploy one scenario session (design
# document 14.6). A convenience the plan doesn't list: it fills the network
# parameters, deploys both scenario stacks and records the session's estate,
# so a Phase 5 session starts with one command.
#
#   1. finops-scenarios in ap-southeast-1, ScenarioSet=ALL, with SubnetId and
#      VpcId looked up from the default VPC (SCENARIO_AZ, default
#      ap-southeast-1a);
#   2. finops-scenarios in us-east-1, ScenarioSet=S6_ONLY (a stack only
#      creates resources in its own region);
#   3. scenarios/estate.py: the estate file for the R13 recovery rate.
#
# Usage (Git Bash, repository root, after `aws sso login`):
#   ./scenarios/deploy-scenarios.sh [--rds] [--dns] [--nvme] [--load] [--no-estate]
#     --rds        IncludeRds=true      (S4: RDS, about USD 0.03 an hour)
#     --dns        IncludeDnsZone=true  (S3n: hosted zone, delete within 12 hours)
#     --nvme       IncludeNvme=true     (S8d: c5d.large, about USD 0.11 an hour)
#     --load       IncludeLoad=true     (S9: m5.large, about USD 2.90 a day)
#     --no-estate  don't write an estate file. Use it when a running session
#                  only switches something off (for example S8d after its
#                  approval request): a new estate file would restart the
#                  session's recovery rate.
# Every switch left out is false. The framework is live, so it starts acting
# on these resources at its next scan. Remove them with ./teardown-scenarios.sh.
# ---------------------------------------------------------------------------
set -euo pipefail

cd "$(dirname "$0")/.."

HOME_REGION="ap-southeast-1"
S6_REGION="us-east-1"
STACK="finops-scenarios"
AZ="${SCENARIO_AZ:-ap-southeast-1a}"
INCLUDE_RDS=false; INCLUDE_DNS=false; INCLUDE_NVME=false; INCLUDE_LOAD=false; ESTATE=true

log() { printf '\n==> %s\n' "$*"; }
die() { printf '\nERROR: %s\n' "$*" >&2; exit 1; }
awsr() { local region="$1"; shift; aws "$@" --region "$region" --output text | tr -d '\r'; }

for arg in "$@"; do
  case "$arg" in
    --rds) INCLUDE_RDS=true ;;
    --dns) INCLUDE_DNS=true ;;
    --nvme) INCLUDE_NVME=true ;;
    --load) INCLUDE_LOAD=true ;;
    --no-estate) ESTATE=false ;;
    -h|--help) sed -n '2,29p' "$0"; exit 0 ;;
    *) die "Unknown option: $arg (see --help)" ;;
  esac
done

command -v aws >/dev/null 2>&1 || die "AWS CLI not found on PATH."
[[ -f scenarios/template.yaml && -f scenarios/estate.py ]] || die "Run from the repository (scenarios/ not found)."

log "Checking AWS session (profile: ${AWS_PROFILE:-default})"
awsr "$HOME_REGION" sts get-caller-identity --query Arn || die "No valid AWS session. Run: aws sso login"

log "Looking up the default VPC and its subnet in $AZ"
VPC_ID="$(awsr "$HOME_REGION" ec2 describe-vpcs --filters Name=is-default,Values=true --query 'Vpcs[0].VpcId')"
[[ "$VPC_ID" == vpc-* ]] || die "No default VPC in $HOME_REGION."
SUBNET_ID="$(awsr "$HOME_REGION" ec2 describe-subnets \
  --filters Name=vpc-id,Values="$VPC_ID" Name=default-for-az,Values=true Name=availability-zone,Values="$AZ" \
  --query 'Subnets[0].SubnetId')"
[[ "$SUBNET_ID" == subnet-* ]] || die "No default subnet in $AZ (set SCENARIO_AZ to another zone)."
echo "VPC $VPC_ID, subnet $SUBNET_ID ($AZ)"
echo "IncludeRds=$INCLUDE_RDS IncludeDnsZone=$INCLUDE_DNS IncludeNvme=$INCLUDE_NVME IncludeLoad=$INCLUDE_LOAD"

log "Deploying $STACK in $HOME_REGION (ScenarioSet=ALL)"
aws cloudformation deploy --region "$HOME_REGION" --stack-name "$STACK" \
  --template-file scenarios/template.yaml --no-fail-on-empty-changeset \
  --parameter-overrides ScenarioSet=ALL SubnetId="$SUBNET_ID" VpcId="$VPC_ID" \
    IncludeRds="$INCLUDE_RDS" IncludeDnsZone="$INCLUDE_DNS" \
    IncludeNvme="$INCLUDE_NVME" IncludeLoad="$INCLUDE_LOAD"

log "Deploying $STACK in $S6_REGION (ScenarioSet=S6_ONLY)"
aws cloudformation deploy --region "$S6_REGION" --stack-name "$STACK" \
  --template-file scenarios/template.yaml --no-fail-on-empty-changeset \
  --parameter-overrides ScenarioSet=S6_ONLY

for region in "$HOME_REGION" "$S6_REGION"; do
  log "$STACK outputs in $region"
  aws cloudformation describe-stacks --region "$region" --stack-name "$STACK" \
    --query 'Stacks[0].Outputs[].[OutputKey,OutputValue]' --output table
done

if [[ "$ESTATE" == true ]]; then
  log "Recording the scenario estate (scenarios/estate.py)"
  PY=""
  for candidate in .venv/Scripts/python.exe .venv/bin/python python3 python; do
    if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c "import boto3" >/dev/null 2>&1; then
      PY="$candidate"; break
    fi
  done
  [[ -n "$PY" ]] || die "No Python with boto3 found (activate the venv). Stacks are deployed; run: python scenarios/estate.py"
  "$PY" scenarios/estate.py
else
  log "--no-estate: estate file not written"
fi

log "Done. The framework acts on these resources from its next scan. Remove them with ./teardown-scenarios.sh"
