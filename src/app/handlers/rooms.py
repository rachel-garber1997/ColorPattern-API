from __future__ import annotations

import os

import boto3
from aws_lambda_powertools import Logger
from aws_lambda_powertools.event_handler import Response, content_types
from aws_lambda_powertools.event_handler.api_gateway import Router
from aws_lambda_powertools.event_handler.exceptions import BadRequestError
from pydantic import ValidationError

from app.models.room import GuessSubmit, PlayerJoin, RoomCreate, RoomStart
from app.repository.rooms_repository import RoomsRepository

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
repository = RoomsRepository(
    table_name=os.environ["TABLE_NAME"],
    dynamodb_resource=_dynamodb_resource(),
)


@router.post("/rooms")
def create_room():
    try:
        payload = RoomCreate.model_validate(router.current_event.json_body)
    except ValidationError as exc:
        raise BadRequestError(str(exc)) from exc

    room = repository.create_room(
        mode=payload.mode,
        sequence_length=payload.sequence_length,
        color_pool_size=payload.color_pool_size,
        allow_repeats=payload.allow_repeats,
        max_guesses=payload.max_guesses,
        creator_player_id=payload.player_id,
        creator_display_name=payload.display_name,
    )
    return Response(
        status_code=201,
        content_type=content_types.APPLICATION_JSON,
        body=room.model_dump_json(),
    )


@router.get("/rooms/<code>")
def get_room(code: str):
    return repository.get_room(code.upper()).model_dump()


@router.post("/rooms/<code>/players")
def join_room(code: str):
    try:
        payload = PlayerJoin.model_validate(router.current_event.json_body)
    except ValidationError as exc:
        raise BadRequestError(str(exc)) from exc

    player = repository.join_room(code.upper(), payload.player_id, payload.display_name)
    return Response(
        status_code=201,
        content_type=content_types.APPLICATION_JSON,
        body=player.model_dump_json(),
    )


@router.post("/rooms/<code>/start")
def start_room(code: str):
    try:
        payload = RoomStart.model_validate(router.current_event.json_body)
    except ValidationError as exc:
        raise BadRequestError(str(exc)) from exc

    return repository.start_room(code.upper(), payload.player_id).model_dump()


@router.post("/rooms/<code>/guesses")
def submit_guess(code: str):
    try:
        payload = GuessSubmit.model_validate(router.current_event.json_body)
    except ValidationError as exc:
        raise BadRequestError(str(exc)) from exc

    try:
        guess = repository.submit_guess(code.upper(), payload.player_id, payload.sequence)
    except ValueError as exc:
        raise BadRequestError(str(exc)) from exc

    return Response(
        status_code=201,
        content_type=content_types.APPLICATION_JSON,
        body=guess.model_dump_json(),
    )
