from __future__ import annotations

import json
import os

from aws_lambda_powertools import Logger, Tracer
from aws_lambda_powertools.event_handler import APIGatewayHttpResolver, Response, content_types
from aws_lambda_powertools.utilities.typing import LambdaContext

from app.exceptions import (
    AlreadyInRoomError,
    CannotFriendSelfError,
    CannotLeaveStartedRoomError,
    DomainError,
    FriendCodeNotFoundError,
    FriendNotFoundError,
    GameAlreadyCompleteError,
    GuessLimitReachedError,
    HostCannotLeaveRoomError,
    InviteNotFoundError,
    NotFriendsError,
    NotRoomCreatorError,
    NotYourTurnError,
    PlayerNotInRoomError,
    ProfileFlourishNotFoundError,
    RoomAlreadyCompleteError,
    RoomAlreadyStartedError,
    RoomFullError,
    RoomNotFoundError,
    RoomNotReadyError,
    ThemeNotFoundError,
    WinEffectNotFoundError,
)
from app.handlers.docs import router as docs_router
from app.handlers.feedback import router as feedback_router
from app.handlers.players import router as players_router
from app.handlers.profile_flourishes import router as profile_flourishes_router
from app.handlers.rooms import router as rooms_router
from app.handlers.themes import router as themes_router
from app.handlers.win_effects import router as win_effects_router
from app.models.health import HealthStatus

logger = Logger()
tracer = Tracer()

app = APIGatewayHttpResolver()
app.include_router(rooms_router)
app.include_router(players_router)
app.include_router(themes_router)
app.include_router(win_effects_router)
app.include_router(profile_flourishes_router)
app.include_router(feedback_router)
app.include_router(docs_router)


@app.get("/health")
def health():
    # Unauthenticated by design (see template.yaml's HealthApi event) - health
    # checks and "what's actually deployed" checks shouldn't need credentials.
    return HealthStatus(
        status="ok",
        version=os.environ.get("APP_VERSION", "dev"),
        stage=os.environ.get("STAGE", "dev"),
    ).model_dump()


def _error_response(status_code: int, ex: Exception) -> Response:
    return Response(
        status_code=status_code,
        content_type=content_types.APPLICATION_JSON,
        body=json.dumps({"message": str(ex)}),
    )


@app.exception_handler(
    [
        RoomNotFoundError,
        FriendNotFoundError,
        FriendCodeNotFoundError,
        InviteNotFoundError,
        ThemeNotFoundError,
        WinEffectNotFoundError,
        ProfileFlourishNotFoundError,
    ]
)
def handle_room_not_found(
    ex: (
        RoomNotFoundError
        | FriendNotFoundError
        | FriendCodeNotFoundError
        | InviteNotFoundError
        | ThemeNotFoundError
        | WinEffectNotFoundError
        | ProfileFlourishNotFoundError
    ),
) -> Response:
    return _error_response(404, ex)


@app.exception_handler([PlayerNotInRoomError, NotRoomCreatorError])
def handle_player_not_in_room(ex: PlayerNotInRoomError | NotRoomCreatorError) -> Response:
    return _error_response(403, ex)


@app.exception_handler([CannotFriendSelfError, NotFriendsError])
def handle_cannot_friend_self(ex: CannotFriendSelfError | NotFriendsError) -> Response:
    return _error_response(400, ex)


@app.exception_handler(
    [
        RoomFullError,
        RoomAlreadyStartedError,
        RoomAlreadyCompleteError,
        RoomNotReadyError,
        NotYourTurnError,
        GameAlreadyCompleteError,
        GuessLimitReachedError,
        HostCannotLeaveRoomError,
        CannotLeaveStartedRoomError,
        AlreadyInRoomError,
    ]
)
def handle_conflict(ex: DomainError) -> Response:
    return _error_response(409, ex)


@logger.inject_lambda_context(log_event=True)
@tracer.capture_lambda_handler
def handler(event: dict, context: LambdaContext) -> dict:
    return app.resolve(event, context)
