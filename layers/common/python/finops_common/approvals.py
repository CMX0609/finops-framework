"""finops-approvals: one item per approval request (Plan 6.0_Final, Phase 3).

Partition key token. Attributes: resource_arn, waste_type (D7, so the
remediator can rebuild the state-table key), action, expires_at (epoch
seconds, also the TTL attribute), expires_at_iso, created_at and used.

The approval handler compares expires_at with the current time itself; TTL
deletion is housekeeping only and can lag by days. Losing the whole table
(the framework stack is redeployed in M4) is safe: the sweep returns any
PENDING_APPROVAL record whose token is gone to DETECTED.

Who calls what:
  remediator        create(), get(), exists()
  approval handler  get(), consume()
"""
from botocore.exceptions import ClientError
import boto3

from .state import iso, utc_now

# consume() outcomes
CONSUMED = "consumed"
ALREADY_USED = "already-used"
EXPIRED = "expired"
MISSING = "missing"


def epoch(when):
    return int(when.timestamp())


class ApprovalStore:
    def __init__(self, table_name, log, dynamodb=None):
        self._table = (dynamodb or boto3.resource("dynamodb")).Table(table_name)
        self._log = log

    def create(self, token, resource_arn, waste_type, action, expires_at, now=None):
        """New, unused request. Never overwrites an existing token."""
        now = now or utc_now()
        self._table.put_item(
            Item={"token": token, "resource_arn": resource_arn, "waste_type": waste_type,
                  "action": action, "expires_at": epoch(expires_at),
                  "expires_at_iso": iso(expires_at), "created_at": iso(now), "used": False},
            ConditionExpression="attribute_not_exists(#t)",
            ExpressionAttributeNames={"#t": "token"},
        )

    def get(self, token):
        if not token:
            return None
        return self._table.get_item(Key={"token": token}, ConsistentRead=True).get("Item")

    def exists(self, token):
        """For the sweep. Raises on a DynamoDB error, so the sweep skips rather than resets."""
        return self.get(token) is not None

    def consume(self, token, now=None):
        """Flip used false -> true, only before expires_at. Returns one outcome.

        A second click, a late click, or a token that was never issued all
        come back as something other than CONSUMED, and nothing changes.
        """
        now = now or utc_now()
        try:
            self._table.update_item(
                Key={"token": token},
                UpdateExpression="SET #u = :true, used_at = :now",
                ConditionExpression="attribute_exists(#t) AND #u = :false AND #e > :epoch",
                ExpressionAttributeNames={"#t": "token", "#u": "used", "#e": "expires_at"},
                ExpressionAttributeValues={":true": True, ":false": False, ":now": iso(now),
                                           ":epoch": epoch(now)},
            )
            return CONSUMED
        except ClientError as err:
            if err.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
        item = self.get(token)
        if item is None:
            outcome = MISSING
        elif item.get("used"):
            outcome = ALREADY_USED
        else:
            outcome = EXPIRED
        self._log.info("approval_not_consumed", outcome=outcome)
        return outcome
