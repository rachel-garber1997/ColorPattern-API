from __future__ import annotations

import os

import boto3
from aws_lambda_powertools import Logger
from aws_lambda_powertools.event_handler import Response, content_types
from aws_lambda_powertools.event_handler.api_gateway import Router
from aws_lambda_powertools.event_handler.exceptions import BadRequestError
from pydantic import ValidationError

from app.models.room import (
    GuessSubmit,
    InviteAccept,
    InviteCreate,
    InviteList,
    PlayerJoin,
    RoomClose,
    RoomCreate,
    RoomList,
    RoomStart,
    SetHidden,
    SetReady,
)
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


def _debug_answer_requested() -> bool:
    # Dev-only escape hatch for manual testing: never honored in prod,
    # regardless of what the caller sends - checked here, not trusted from
    # any client-controlled value.
    if os.environ.get("STAGE") != "dev":
        return False
    header_value = router.current_event.headers.get("X-Debug-Answer", "")
    return header_value.strip().lower() in ("true", "1")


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
        reveal_answer=_debug_answer_requested(),
    )
    return Response(
        status_code=201,
        content_type=content_types.APPLICATION_JSON,
        body=room.model_dump_json(),
    )


@router.get("/rooms/<code>")
def get_room(code: str):
    return repository.get_room(code.upper(), reveal_answer=_debug_answer_requested()).model_dump()


@router.post("/rooms/<code>/players")
def join_room(code: str):
    try:
        payload = PlayerJoin.model_validate(router.current_event.json_body)
    except ValidationError as exc:
        raise BadRequestError(str(exc)) from exc

    player = repository.join_room(
        code.upper(), payload.mode, payload.player_id, payload.display_name
    )
    return Response(
        status_code=201,
        content_type=content_types.APPLICATION_JSON,
        body=player.model_dump_json(),
    )


@router.put("/rooms/<code>/players/<player_id>/ready")
def set_ready(code: str, player_id: str):
    try:
        # A body is optional here - is_ready defaults to true, so a client
        # can just PUT with no body to mark themselves ready.
        raw_body = router.current_event.json_body if router.current_event.body else {}
        payload = SetReady.model_validate(raw_body)
    except ValidationError as exc:
        raise BadRequestError(str(exc)) from exc

    player = repository.set_ready(code.upper(), player_id, payload.is_ready)
    return Response(
        status_code=200,
        content_type=content_types.APPLICATION_JSON,
        body=player.model_dump_json(),
    )


@router.put("/rooms/<code>/players/<player_id>/hidden")
def set_hidden(code: str, player_id: str):
    try:
        # A body is optional here too - hidden defaults to true, so a
        # client can just PUT with no body to hide it.
        raw_body = router.current_event.json_body if router.current_event.body else {}
        payload = SetHidden.model_validate(raw_body)
    except ValidationError as exc:
        raise BadRequestError(str(exc)) from exc

    player = repository.set_hidden(code.upper(), player_id, payload.hidden)
    return Response(
        status_code=200,
        content_type=content_types.APPLICATION_JSON,
        body=player.model_dump_json(),
    )


@router.delete("/rooms/<code>/players/<player_id>")
def leave_room(code: str, player_id: str):
    repository.leave_room(code.upper(), player_id)
    return Response(status_code=204)


@router.post("/rooms/<code>/start")
def start_room(code: str):
    try:
        payload = RoomStart.model_validate(router.current_event.json_body)
    except ValidationError as exc:
        raise BadRequestError(str(exc)) from exc

    return repository.start_room(
        code.upper(), payload.player_id, reveal_answer=_debug_answer_requested()
    ).model_dump()


@router.delete("/rooms/<code>")
def close_room(code: str):
    try:
        payload = RoomClose.model_validate(router.current_event.json_body)
    except ValidationError as exc:
        raise BadRequestError(str(exc)) from exc

    repository.close_room(code.upper(), payload.player_id)
    return Response(status_code=204)


@router.get("/players/<player_id>/rooms")
def list_rooms_for_player(player_id: str):
    summaries = repository.list_rooms_for_player(player_id)
    return RoomList(rooms=summaries).model_dump()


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


@router.post("/rooms/<code>/invites")
def create_invite(code: str):
    try:
        payload = InviteCreate.model_validate(router.current_event.json_body)
    except ValidationError as exc:
        raise BadRequestError(str(exc)) from exc

    invite = repository.create_invite(code.upper(), payload.player_id, payload.friend_player_id)
    return Response(
        status_code=201,
        content_type=content_types.APPLICATION_JSON,
        body=invite.model_dump_json(),
    )


@router.get("/players/<player_id>/invites")
def list_invites(player_id: str):
    invites = repository.list_invites_for_player(player_id)
    return InviteList(invites=invites).model_dump()


@router.post("/rooms/<code>/invites/<invitee_player_id>/accept")
def accept_invite(code: str, invitee_player_id: str):
    try:
        payload = InviteAccept.model_validate(router.current_event.json_body)
    except ValidationError as exc:
        raise BadRequestError(str(exc)) from exc

    player = repository.accept_invite(code.upper(), invitee_player_id, payload.display_name)
    return Response(
        status_code=201,
        content_type=content_types.APPLICATION_JSON,
        body=player.model_dump_json(),
    )


@router.post("/rooms/<code>/invites/<invitee_player_id>/decline")
def decline_invite(code: str, invitee_player_id: str):
    repository.decline_invite(code.upper(), invitee_player_id)
    return Response(status_code=204)
