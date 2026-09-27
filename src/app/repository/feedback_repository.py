from __future__ import annotations

import uuid
from datetime import datetime, timezone

import boto3


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class FeedbackRepository:
    """Player-submitted bug reports and feature requests - a flat, append-
    only log, not data tied to any room or scoped per-player like friends or
    device tokens are. Deliberately kept in one fixed partition
    (PK="FEEDBACK", SK=<timestamp>#<id> so it sorts chronologically) rather
    than spread across PROFILE#<playerId> partitions: the whole point is to
    read this back as a single list from the AWS console (a plain Query
    against one partition key), not look it up per-player. player_id is
    still recorded on every item so a specific report can be traced back to
    whoever sent it. No TTL - unlike room data, feedback is meant to stick
    around until a person reads it.
    """

    def __init__(self, table_name: str, dynamodb_resource=None):
        resource = dynamodb_resource or boto3.resource("dynamodb")
        self._table = resource.Table(table_name)

    def submit_feedback(self, player_id: str, category: str, message: str) -> None:
        now = _now_iso()
        feedback_id = str(uuid.uuid4())
        self._table.put_item(
            Item={
                "PK": "FEEDBACK",
                "SK": f"{now}#{feedback_id}",
                "feedback_id": feedback_id,
                "player_id": player_id,
                "category": category,
                "message": message,
                "created_at": now,
            }
        )
