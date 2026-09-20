from __future__ import annotations

import os

import boto3
from aws_lambda_powertools import Logger
from aws_lambda_powertools.event_handler import Response, content_types
from aws_lambda_powertools.event_handler.api_gateway import Router
from aws_lambda_powertools.event_handler.exceptions import BadRequestError
from pydantic import ValidationError

from app.models.pattern import PatternCreate, PatternUpdate
from app.repository.patterns_repository import PatternsRepository

logger = Logger()
router = Router()


def _dynamodb_resource():
    # Set only for `sam local` runs against DynamoDB Local; unset (and thus
    # None) in every deployed environment, where boto3 talks to real AWS.
    endpoint_url = os.environ.get("DYNAMODB_ENDPOINT_URL")
    if not endpoint_url:
        return None
    return boto3.resource("dynamodb", endpoint_url=endpoint_url)


# Created once per cold start and reused across warm invocations.
repository = PatternsRepository(
    table_name=os.environ["TABLE_NAME"],
    dynamodb_resource=_dynamodb_resource(),
)

DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 100


@router.get("/patterns")
def list_patterns():
    params = router.current_event.query_string_parameters or {}

    try:
        limit = min(int(params.get("limit", DEFAULT_PAGE_SIZE)), MAX_PAGE_SIZE)
    except ValueError as exc:
        raise BadRequestError("`limit` must be an integer") from exc

    patterns, next_token = repository.list(limit=limit, next_token=params.get("next_token"))

    body = {"patterns": [pattern.model_dump() for pattern in patterns]}
    if next_token:
        body["next_token"] = next_token
    return body


@router.post("/patterns")
def create_pattern():
    try:
        payload = PatternCreate.model_validate(router.current_event.json_body)
    except ValidationError as exc:
        raise BadRequestError(exc.errors()) from exc

    pattern = repository.create(payload)
    return Response(
        status_code=201,
        content_type=content_types.APPLICATION_JSON,
        body=pattern.model_dump_json(),
    )


@router.get("/patterns/<pattern_id>")
def get_pattern(pattern_id: str):
    return repository.get(pattern_id).model_dump()


@router.put("/patterns/<pattern_id>")
def update_pattern(pattern_id: str):
    try:
        payload = PatternUpdate.model_validate(router.current_event.json_body)
    except ValidationError as exc:
        raise BadRequestError(exc.errors()) from exc

    return repository.update(pattern_id, payload).model_dump()


@router.delete("/patterns/<pattern_id>")
def delete_pattern(pattern_id: str):
    repository.delete(pattern_id)
    return Response(status_code=204, content_type=content_types.APPLICATION_JSON, body=None)
