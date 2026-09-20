from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import boto3

from app.exceptions import PatternNotFoundError
from app.models.pattern import Pattern, PatternCreate, PatternUpdate
from app.utils.pagination import decode_token, encode_token


class PatternsRepository:
    """Thin data-access layer around the Patterns DynamoDB table.

    Keeps AWS SDK / table-shape details out of the HTTP handlers, and accepts
    an injected boto3 resource so tests can point it at moto instead of AWS.
    """

    def __init__(self, table_name: str, dynamodb_resource=None):
        resource = dynamodb_resource or boto3.resource("dynamodb")
        self._table = resource.Table(table_name)

    def create(self, data: PatternCreate) -> Pattern:
        now = datetime.now(timezone.utc).isoformat()
        pattern = Pattern(id=str(uuid4()), created_at=now, updated_at=now, **data.model_dump())
        self._table.put_item(Item=pattern.model_dump())
        return pattern

    def get(self, pattern_id: str) -> Pattern:
        response = self._table.get_item(Key={"id": pattern_id})
        if "Item" not in response:
            raise PatternNotFoundError(pattern_id)
        return Pattern(**response["Item"])

    def list(
        self, limit: int = 20, next_token: str | None = None
    ) -> tuple[list[Pattern], str | None]:
        kwargs: dict = {"Limit": limit}
        if next_token:
            kwargs["ExclusiveStartKey"] = decode_token(next_token)

        response = self._table.scan(**kwargs)
        patterns = [Pattern(**raw) for raw in response.get("Items", [])]

        new_token = None
        if "LastEvaluatedKey" in response:
            new_token = encode_token(response["LastEvaluatedKey"])

        return patterns, new_token

    def update(self, pattern_id: str, data: PatternUpdate) -> Pattern:
        self.get(pattern_id)  # raises PatternNotFoundError if missing

        updates = data.model_dump(exclude_unset=True)
        if not updates:
            return self.get(pattern_id)

        updates["updated_at"] = datetime.now(timezone.utc).isoformat()

        expression_names = {f"#{key}": key for key in updates}
        expression_values = {f":{key}": value for key, value in updates.items()}
        update_expression = "SET " + ", ".join(f"#{key} = :{key}" for key in updates)

        self._table.update_item(
            Key={"id": pattern_id},
            UpdateExpression=update_expression,
            ExpressionAttributeNames=expression_names,
            ExpressionAttributeValues=expression_values,
        )
        return self.get(pattern_id)

    def delete(self, pattern_id: str) -> None:
        self.get(pattern_id)  # raises PatternNotFoundError if missing
        self._table.delete_item(Key={"id": pattern_id})
