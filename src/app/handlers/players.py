from __future__ import annotations

import os

import boto3
from aws_lambda_powertools import Logger
from aws_lambda_powertools.event_handler import Response, content_types
from aws_lambda_powertools.event_handler.api_gateway import Router
from aws_lambda_powertools.event_handler.exceptions import BadRequestError
from pydantic import ValidationError

from app.models.player import AddFriend, FriendCode, FriendList, RegisterDeviceToken, RenameFriend
from app.repository.players_repository import PlayersRepository

logger = Logger()
router = Router()


def _dynamodb_resource():
    endpoint_url = os.environ.get("DYNAMODB_ENDPOINT_URL")
    if not endpoint_url:
        return None
    return boto3.resource("dynamodb", endpoint_url=endpoint_url)


# Created once per cold start and reused across warm invocations - same
# pattern as rooms.py's module-level `repository`.
repository = PlayersRepository(
    table_name=os.environ["TABLE_NAME"],
    dynamodb_resource=_dynamodb_resource(),
    apns_sandbox_platform_application_arn=os.environ.get("APNS_SANDBOX_PLATFORM_APPLICATION_ARN"),
    apns_production_platform_application_arn=os.environ.get(
        "APNS_PRODUCTION_PLATFORM_APPLICATION_ARN"
    ),
)


@router.post("/players/<player_id>/device-token")
def register_device_token(player_id: str):
    try:
        payload = RegisterDeviceToken.model_validate(router.current_event.json_body)
    except ValidationError as exc:
        raise BadRequestError(str(exc)) from exc

    repository.register_device_token(player_id, payload.device_token, payload.environment)
    return Response(status_code=201)


@router.post("/players/<player_id>/friend-code")
def get_friend_code(player_id: str):
    code = repository.get_or_create_friend_code(player_id)
    return FriendCode(friend_code=code).model_dump()


@router.post("/players/<player_id>/friend-code/regenerate")
def regenerate_friend_code(player_id: str):
    code = repository.regenerate_friend_code(player_id)
    return FriendCode(friend_code=code).model_dump()


@router.post("/players/<player_id>/friends")
def add_friend(player_id: str):
    try:
        payload = AddFriend.model_validate(router.current_event.json_body)
    except ValidationError as exc:
        raise BadRequestError(str(exc)) from exc

    friend = repository.add_friend(player_id, payload.friend_code.upper(), payload.nickname)
    return Response(
        status_code=201,
        content_type=content_types.APPLICATION_JSON,
        body=friend.model_dump_json(),
    )


@router.get("/players/<player_id>/friends")
def list_friends(player_id: str):
    friends = repository.list_friends(player_id)
    return FriendList(friends=friends).model_dump()


@router.put("/players/<player_id>/friends/<friend_player_id>")
def rename_friend(player_id: str, friend_player_id: str):
    try:
        payload = RenameFriend.model_validate(router.current_event.json_body)
    except ValidationError as exc:
        raise BadRequestError(str(exc)) from exc

    friend = repository.rename_friend(player_id, friend_player_id, payload.nickname)
    return Response(
        status_code=200,
        content_type=content_types.APPLICATION_JSON,
        body=friend.model_dump_json(),
    )


@router.delete("/players/<player_id>/friends/<friend_player_id>")
def remove_friend(player_id: str, friend_player_id: str):
    repository.remove_friend(player_id, friend_player_id)
    return Response(status_code=204)
