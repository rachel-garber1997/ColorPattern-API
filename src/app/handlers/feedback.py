from __future__ import annotations

import os

import boto3
from aws_lambda_powertools import Logger
from aws_lambda_powertools.event_handler import Response
from aws_lambda_powertools.event_handler.api_gateway import Router
from aws_lambda_powertools.event_handler.exceptions import BadRequestError
from pydantic import ValidationError

from app.models.feedback import SubmitFeedback
from app.repository.feedback_repository import FeedbackRepository

logger = Logger()
router = Router()


def _dynamodb_resource():
    endpoint_url = os.environ.get("DYNAMODB_ENDPOINT_URL")
    if not endpoint_url:
        return None
    return boto3.resource("dynamodb", endpoint_url=endpoint_url)


repository = FeedbackRepository(
    table_name=os.environ["TABLE_NAME"],
    dynamodb_resource=_dynamodb_resource(),
)


@router.post("/players/<player_id>/feedback")
def submit_feedback(player_id: str):
    try:
        payload = SubmitFeedback.model_validate(router.current_event.json_body)
    except ValidationError as exc:
        raise BadRequestError(str(exc)) from exc

    repository.submit_feedback(player_id, payload.category.value, payload.message)
    return Response(status_code=201)
