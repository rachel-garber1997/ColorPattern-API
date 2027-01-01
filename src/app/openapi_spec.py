"""OpenAPI description of every route, built from the same Pydantic models
the handlers validate requests with and serialize responses from.

Served at runtime as GET /openapi.json (and rendered by GET /docs, see
handlers/docs.py). `make openapi` also writes it to openapi.json, and
tests/unit/test_openapi_spec.py fails if a route is added to a handler
without an entry here, or if the committed openapi.json falls out of date.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from pydantic import BaseModel
from pydantic.json_schema import models_json_schema

from app.models.feedback import SubmitFeedback
from app.models.health import HealthStatus
from app.models.player import (
    AddFriend,
    Friend,
    FriendCode,
    FriendList,
    RegisterDeviceToken,
    RenameFriend,
)
from app.models.profile_flourish import (
    EquippedProfileFlourish,
    EquipProfileFlourish,
    ProfileFlourishCatalog,
)
from app.models.room import (
    Guess,
    GuessSubmit,
    Invite,
    InviteAccept,
    InviteCreate,
    InviteList,
    Player,
    PlayerJoin,
    Room,
    RoomClose,
    RoomCreate,
    RoomList,
    RoomStart,
    RoomState,
    SetHidden,
    SetReady,
)
from app.models.theme import EquippedTheme, EquipTheme, ThemeCatalog
from app.models.win_effect import EquippedWinEffect, EquipWinEffect, WinEffectCatalog

ERROR_DESCRIPTIONS = {
    400: "Invalid request body, or a rule like adding your own friend code",
    403: "Not a member of the room, or not its creator",
    404: "No such room, friend, friend code, invite or catalog item",
    409: "Conflicts with the room's current state (full, started, not your turn...)",
}

DEBUG_ANSWER_HEADER = {
    "name": "X-Debug-Answer",
    "in": "header",
    "required": False,
    "description": "Dev stage only: `true` includes the secret `answer`. Ignored in prod.",
    "schema": {"type": "string"},
}


@dataclass(frozen=True)
class Route:
    method: str
    path: str  # Powertools style, e.g. /rooms/<code>
    summary: str
    tag: str
    status: int = 200
    request: type[BaseModel] | None = None
    response: type[BaseModel] | None = None
    errors: tuple[int, ...] = ()
    auth: bool = True
    headers: tuple[dict, ...] = field(default_factory=tuple)


ROUTES: list[Route] = [
    Route("GET", "/health", "Liveness and what's deployed", "Health",
          response=HealthStatus, auth=False),
    Route("GET", "/docs", "Swagger UI for this API (HTML)", "Docs", auth=False),
    Route("GET", "/openapi.json", "This OpenAPI spec", "Docs", auth=False),
    # Rooms
    Route("POST", "/rooms", "Create a room (the creator is auto-joined)", "Rooms",
          status=201, request=RoomCreate, response=Room, errors=(400,),
          headers=(DEBUG_ANSWER_HEADER,)),
    Route("GET", "/rooms/<code>", "Full room state", "Rooms",
          response=RoomState, errors=(404,), headers=(DEBUG_ANSWER_HEADER,)),
    Route("POST", "/rooms/<code>/players", "Join a room", "Rooms",
          status=201, request=PlayerJoin, response=Player, errors=(400, 404, 409)),
    Route("PUT", "/rooms/<code>/players/<player_id>/ready", "Set this player's ready flag",
          "Rooms", request=SetReady, response=Player, errors=(400, 403, 404)),
    Route("PUT", "/rooms/<code>/players/<player_id>/hidden",
          "Hide or un-hide the room from this player's room list", "Rooms",
          request=SetHidden, response=Player, errors=(400, 403, 404)),
    Route("DELETE", "/rooms/<code>/players/<player_id>", "Leave a room (idempotent)", "Rooms",
          status=204, errors=(404, 409)),
    Route("POST", "/rooms/<code>/start", "Start the game (creator only)", "Rooms",
          request=RoomStart, response=RoomState, errors=(400, 403, 404, 409),
          headers=(DEBUG_ANSWER_HEADER,)),
    Route("DELETE", "/rooms/<code>", "Close the room and delete everything (creator only)",
          "Rooms", status=204, request=RoomClose, errors=(400, 403, 404)),
    Route("GET", "/players/<player_id>/rooms", "Every room this player has joined", "Rooms",
          response=RoomList),
    Route("POST", "/rooms/<code>/guesses", "Submit a guess", "Rooms",
          status=201, request=GuessSubmit, response=Guess, errors=(400, 403, 404, 409)),
    # Invites
    Route("POST", "/rooms/<code>/invites", "Invite a friend to this room", "Invites",
          status=201, request=InviteCreate, response=Invite, errors=(400, 403, 404, 409)),
    Route("GET", "/players/<player_id>/invites", "Pending invites addressed to this player",
          "Invites", response=InviteList),
    Route("POST", "/rooms/<code>/invites/<invitee_player_id>/accept",
          "Accept an invite and join the room", "Invites",
          status=201, request=InviteAccept, response=Player, errors=(400, 404, 409)),
    Route("POST", "/rooms/<code>/invites/<invitee_player_id>/decline",
          "Decline an invite without joining", "Invites", status=204, errors=(404,)),
    # Players & friends
    Route("POST", "/players/<player_id>/device-token", "Register this device's push token",
          "Players", status=201, request=RegisterDeviceToken, errors=(400,)),
    Route("POST", "/players/<player_id>/friend-code",
          "Get (creating on first call) this player's friend code", "Friends",
          response=FriendCode),
    Route("POST", "/players/<player_id>/friend-code/regenerate",
          "Replace this player's friend code", "Friends", response=FriendCode),
    Route("POST", "/players/<player_id>/friends", "Redeem a friend code (mutual)", "Friends",
          status=201, request=AddFriend, response=Friend, errors=(400, 404)),
    Route("GET", "/players/<player_id>/friends", "This player's friends", "Friends",
          response=FriendList),
    Route("PUT", "/players/<player_id>/friends/<friend_player_id>",
          "Rename a friend (this player's copy only)", "Friends",
          request=RenameFriend, response=Friend, errors=(400, 404)),
    Route("DELETE", "/players/<player_id>/friends/<friend_player_id>",
          "Remove a friend (mutual, idempotent)", "Friends", status=204),
    # Cosmetics
    Route("GET", "/themes", "Peg theme catalog", "Cosmetics", response=ThemeCatalog),
    Route("GET", "/players/<player_id>/equipped-theme", "This player's equipped theme",
          "Cosmetics", response=EquippedTheme),
    Route("PUT", "/players/<player_id>/equipped-theme", "Equip a theme", "Cosmetics",
          request=EquipTheme, response=EquippedTheme, errors=(400, 404)),
    Route("GET", "/win-effects", "Win effect catalog", "Cosmetics", response=WinEffectCatalog),
    Route("GET", "/players/<player_id>/equipped-win-effect",
          "This player's equipped win effect", "Cosmetics", response=EquippedWinEffect),
    Route("PUT", "/players/<player_id>/equipped-win-effect", "Equip a win effect",
          "Cosmetics", request=EquipWinEffect, response=EquippedWinEffect, errors=(400, 404)),
    Route("GET", "/profile-flourishes", "Profile flourish catalog", "Cosmetics",
          response=ProfileFlourishCatalog),
    Route("GET", "/players/<player_id>/equipped-flourish",
          "This player's equipped flourish (readable by anyone)", "Cosmetics",
          response=EquippedProfileFlourish),
    Route("PUT", "/players/<player_id>/equipped-flourish", "Equip a profile flourish",
          "Cosmetics", request=EquipProfileFlourish, response=EquippedProfileFlourish,
          errors=(400, 404)),
    # Feedback
    Route("POST", "/players/<player_id>/feedback", "Send a bug report or feature request",
          "Feedback", status=201, request=SubmitFeedback, errors=(400,)),
]


def _openapi_path(path: str) -> str:
    return path.replace("<", "{").replace(">", "}")


def _path_params(path: str) -> list[str]:
    return [part[1:-1] for part in path.split("/") if part.startswith("<")]


def _operation_id(route: Route) -> str:
    # e.g. PUT /players/<player_id>/equipped-theme -> put_players_player_id_equipped_theme
    slug = re.sub(r"[^a-z0-9]+", "_", route.path.lower()).strip("_")
    return f"{route.method.lower()}_{slug}"


def build_openapi(version: str = "1.0.0") -> dict:
    models: list[tuple[type[BaseModel], str]] = []
    for route in ROUTES:
        if route.request is not None and (route.request, "validation") not in models:
            models.append((route.request, "validation"))
        if route.response is not None and (route.response, "serialization") not in models:
            models.append((route.response, "serialization"))

    refs, top = models_json_schema(models, ref_template="#/components/schemas/{model}")
    schemas = dict(sorted(top.get("$defs", {}).items()))
    schemas["Error"] = {
        "type": "object",
        "properties": {
            "message": {"type": "string"},
            "statusCode": {"type": "integer", "description": "Present on 400 validation errors"},
        },
        "required": ["message"],
    }

    paths: dict[str, dict] = {}
    for route in ROUTES:
        op: dict = {
            "operationId": _operation_id(route),
            "summary": route.summary,
            "tags": [route.tag],
        }
        params = [
            {"name": p, "in": "path", "required": True, "schema": {"type": "string"}}
            for p in _path_params(route.path)
        ] + list(route.headers)
        if params:
            op["parameters"] = params
        if route.request is not None:
            op["requestBody"] = {
                "required": True,
                "content": {"application/json": {
                    "schema": refs[(route.request, "validation")]}},
            }
        ok: dict = {"description": "No content" if route.status == 204 else "Success"}
        if route.response is not None:
            ok["content"] = {"application/json": {
                "schema": refs[(route.response, "serialization")]}}
        responses = {str(route.status): ok}
        for code in route.errors:
            responses[str(code)] = {
                "description": ERROR_DESCRIPTIONS[code],
                "content": {"application/json": {
                    "schema": {"$ref": "#/components/schemas/Error"}}},
            }
        if route.auth:
            # API Gateway's authorizer rejects a missing or wrong key with a
            # plain 403 before the handler ever runs (no identity source is
            # configured, so it never answers 401).
            forbidden = responses.setdefault("403", {"description": ""})
            forbidden["description"] = " / ".join(
                d for d in ("Missing or wrong x-api-key", forbidden["description"]) if d
            )
        op["responses"] = responses
        if not route.auth:
            op["security"] = []
        paths.setdefault(_openapi_path(route.path), {})[route.method.lower()] = op

    return {
        "openapi": "3.1.0",
        "info": {
            "title": "ColorPattern API",
            "version": version,
            "description": "Generated by `make openapi` from src/app/openapi_spec.py - "
            "edit that file, not this one.",
        },
        "servers": [
            {"url": "{baseUrl}", "variables": {"baseUrl": {"default": "http://127.0.0.1:3000"}}}
        ],
        "security": [{"apiKey": []}],
        "tags": [{"name": t} for t in dict.fromkeys(r.tag for r in ROUTES)],
        "paths": paths,
        "components": {
            "schemas": schemas,
            "securitySchemes": {
                "apiKey": {"type": "apiKey", "in": "header", "name": "x-api-key"}
            },
        },
    }
