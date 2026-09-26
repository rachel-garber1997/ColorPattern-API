import json

import app.handlers.rooms as rooms_module
from app.main import app
from app.models.room import GameMode

CREATOR_ID = "creator"
CREATOR_NAME = "Creator"


def make_event(
    method: str,
    path: str,
    body: dict | None = None,
    query: dict | None = None,
    headers: dict | None = None,
) -> dict:
    """Build a minimal API Gateway HTTP API (payload format 2.0) event."""
    query_string = "&".join(f"{k}={v}" for k, v in (query or {}).items())
    return {
        "version": "2.0",
        "routeKey": f"{method} {path}",
        "rawPath": path,
        "rawQueryString": query_string,
        "queryStringParameters": query or None,
        "headers": {"content-type": "application/json", **(headers or {})},
        "requestContext": {"stage": "$default", "http": {"method": method, "path": path}},
        "isBase64Encoded": False,
        "body": json.dumps(body) if body is not None else None,
    }


def _create_room(repository, mode: GameMode = GameMode.COOP, **overrides):
    return repository.create_room(
        mode,
        overrides.pop("sequence_length", 4),
        overrides.pop("color_pool_size", 6),
        allow_repeats=overrides.pop("allow_repeats", True),
        max_guesses=overrides.pop("max_guesses", 10),
        creator_player_id=CREATOR_ID,
        creator_display_name=CREATOR_NAME,
    )


def test_create_room_returns_room(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)

    response = app.resolve(
        make_event(
            "POST",
            "/rooms",
            body={
                "mode": "competitive",
                "sequence_length": 4,
                "color_pool_size": 6,
                "player_id": CREATOR_ID,
                "display_name": CREATOR_NAME,
            },
        ),
        lambda_context,
    )

    assert response["statusCode"] == 201
    body = json.loads(response["body"])
    assert len(body["code"]) == 6
    assert body["mode"] == "competitive"
    assert body["created_by"] == CREATOR_ID
    assert len(body["seed_guesses"]) == 4


def test_create_room_uses_defaults(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)

    response = app.resolve(
        make_event(
            "POST",
            "/rooms",
            body={"mode": "coop", "player_id": CREATOR_ID, "display_name": CREATOR_NAME},
        ),
        lambda_context,
    )

    assert response["statusCode"] == 201
    body = json.loads(response["body"])
    assert body["sequence_length"] == 4
    assert body["color_pool_size"] == 6
    assert body["allow_repeats"] is True
    assert body["max_guesses"] == 10
    assert body["seed_guesses"] == []


def test_create_room_missing_player_id_returns_400(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)

    response = app.resolve(
        make_event("POST", "/rooms", body={"mode": "coop", "display_name": CREATOR_NAME}),
        lambda_context,
    )

    assert response["statusCode"] == 400


def test_create_room_rejects_infeasible_no_repeats_combo(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)

    response = app.resolve(
        make_event(
            "POST",
            "/rooms",
            body={
                "mode": "coop",
                "sequence_length": 5,
                "color_pool_size": 3,
                "allow_repeats": False,
                "player_id": CREATOR_ID,
                "display_name": CREATOR_NAME,
            },
        ),
        lambda_context,
    )

    assert response["statusCode"] == 400


def test_create_room_rejects_max_guesses_above_cap(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)

    response = app.resolve(
        make_event(
            "POST",
            "/rooms",
            body={
                "mode": "coop",
                "max_guesses": 51,
                "player_id": CREATOR_ID,
                "display_name": CREATOR_NAME,
            },
        ),
        lambda_context,
    )

    assert response["statusCode"] == 400


def test_create_room_invalid_mode_returns_400(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)

    response = app.resolve(
        make_event(
            "POST",
            "/rooms",
            body={"mode": "not-a-real-mode", "player_id": CREATOR_ID, "display_name": CREATOR_NAME},
        ),
        lambda_context,
    )

    assert response["statusCode"] == 400


def test_join_room_returns_player(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)
    room = _create_room(repository)

    response = app.resolve(
        make_event(
            "POST",
            f"/rooms/{room.code}/players",
            body={"mode": "coop", "player_id": "alice", "display_name": "Alice"},
        ),
        lambda_context,
    )

    assert response["statusCode"] == 201
    body = json.loads(response["body"])
    assert body["player_id"] == "alice"
    assert body["display_name"] == "Alice"


def test_join_room_missing_display_name_returns_400(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)
    room = _create_room(repository)

    response = app.resolve(
        make_event(
            "POST",
            f"/rooms/{room.code}/players",
            body={"mode": "coop", "player_id": "alice"},
        ),
        lambda_context,
    )

    assert response["statusCode"] == 400


def test_join_full_room_returns_409(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)
    room = _create_room(repository)
    # 3 more on top of the auto-joined creator = 4 total, room full.
    for i in range(3):
        repository.join_room(room.code, GameMode.COOP, f"p{i}", f"Player {i}")

    response = app.resolve(
        make_event(
            "POST",
            f"/rooms/{room.code}/players",
            body={"mode": "coop", "player_id": "p5", "display_name": "Player 5"},
        ),
        lambda_context,
    )

    assert response["statusCode"] == 409


def test_join_room_wrong_mode_returns_404(repository, lambda_context, monkeypatch):
    # A competitive room's code used through the co-op join flow must look
    # exactly like a nonexistent code to the caller.
    monkeypatch.setattr(rooms_module, "repository", repository)
    room = _create_room(repository, GameMode.COMPETITIVE)

    response = app.resolve(
        make_event(
            "POST",
            f"/rooms/{room.code}/players",
            body={"mode": "coop", "player_id": "alice", "display_name": "Alice"},
        ),
        lambda_context,
    )

    assert response["statusCode"] == 404


def test_set_ready_returns_updated_player(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)
    room = _create_room(repository)
    repository.join_room(room.code, GameMode.COOP, "alice", "Alice")

    response = app.resolve(
        make_event("PUT", f"/rooms/{room.code}/players/alice/ready", body={"is_ready": True}),
        lambda_context,
    )

    assert response["statusCode"] == 200
    body = json.loads(response["body"])
    assert body["player_id"] == "alice"
    assert body["is_ready"] is True


def test_set_ready_defaults_to_true_without_a_body(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)
    room = _create_room(repository)
    repository.join_room(room.code, GameMode.COOP, "alice", "Alice")

    response = app.resolve(
        make_event("PUT", f"/rooms/{room.code}/players/alice/ready"),
        lambda_context,
    )

    assert response["statusCode"] == 200
    assert json.loads(response["body"])["is_ready"] is True


def test_set_ready_can_unset(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)
    room = _create_room(repository)
    repository.join_room(room.code, GameMode.COOP, "alice", "Alice")
    repository.set_ready(room.code, "alice", True)

    response = app.resolve(
        make_event("PUT", f"/rooms/{room.code}/players/alice/ready", body={"is_ready": False}),
        lambda_context,
    )

    assert response["statusCode"] == 200
    assert json.loads(response["body"])["is_ready"] is False


def test_set_ready_unknown_room_returns_404(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)

    response = app.resolve(
        make_event("PUT", "/rooms/ZZZZZZ/players/alice/ready", body={"is_ready": True}),
        lambda_context,
    )

    assert response["statusCode"] == 404


def test_set_ready_non_member_returns_403(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)
    room = _create_room(repository)

    response = app.resolve(
        make_event("PUT", f"/rooms/{room.code}/players/stranger/ready", body={"is_ready": True}),
        lambda_context,
    )

    assert response["statusCode"] == 403


def test_get_room_includes_ready_state(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)
    room = _create_room(repository, GameMode.COMPETITIVE)
    repository.join_room(room.code, GameMode.COMPETITIVE, "alice", "Alice")
    repository.set_ready(room.code, "alice", True)

    response = app.resolve(make_event("GET", f"/rooms/{room.code}"), lambda_context)

    body = json.loads(response["body"])
    alice = next(p for p in body["players"] if p["player_id"] == "alice")
    creator = next(p for p in body["players"] if p["player_id"] == CREATOR_ID)
    assert alice["is_ready"] is True
    assert creator["is_ready"] is False


def test_leave_room_removes_player_and_returns_204(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)
    room = _create_room(repository)
    repository.join_room(room.code, GameMode.COOP, "alice", "Alice")

    response = app.resolve(
        make_event("DELETE", f"/rooms/{room.code}/players/alice"), lambda_context
    )

    assert response["statusCode"] == 204
    state = repository.get_room(room.code)
    assert "alice" not in [p.player_id for p in state.players]


def test_leave_room_unknown_room_returns_404(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)

    response = app.resolve(make_event("DELETE", "/rooms/ZZZZZZ/players/alice"), lambda_context)

    assert response["statusCode"] == 404


def test_leave_room_by_creator_returns_409(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)
    room = _create_room(repository)

    response = app.resolve(
        make_event("DELETE", f"/rooms/{room.code}/players/{CREATOR_ID}"), lambda_context
    )

    assert response["statusCode"] == 409


def test_leave_room_after_started_returns_409(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)
    room = _create_room(repository)
    repository.join_room(room.code, GameMode.COOP, "alice", "Alice")
    repository.start_room(room.code, CREATOR_ID)

    response = app.resolve(
        make_event("DELETE", f"/rooms/{room.code}/players/alice"), lambda_context
    )

    assert response["statusCode"] == 409


def test_competitive_join_allowed_after_start_returns_201(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)
    room = _create_room(repository, GameMode.COMPETITIVE)
    repository.start_room(room.code, CREATOR_ID)

    response = app.resolve(
        make_event(
            "POST",
            f"/rooms/{room.code}/players",
            body={"mode": "competitive", "player_id": "alice", "display_name": "Alice"},
        ),
        lambda_context,
    )

    assert response["statusCode"] == 201


def test_competitive_join_rejected_once_complete_returns_409(
    repository, lambda_context, monkeypatch
):
    monkeypatch.setattr(rooms_module, "repository", repository)
    room = _create_room(repository, GameMode.COMPETITIVE)
    answer = repository.get_room(room.code, reveal_answer=True).answer
    repository.submit_guess(room.code, CREATOR_ID, answer)

    response = app.resolve(
        make_event(
            "POST",
            f"/rooms/{room.code}/players",
            body={"mode": "competitive", "player_id": "alice", "display_name": "Alice"},
        ),
        lambda_context,
    )

    assert response["statusCode"] == 409


def test_list_rooms_for_player_returns_rooms(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)
    room = _create_room(repository, GameMode.COOP)

    response = app.resolve(make_event("GET", f"/players/{CREATOR_ID}/rooms"), lambda_context)

    assert response["statusCode"] == 200
    body = json.loads(response["body"])
    assert [r["code"] for r in body["rooms"]] == [room.code]


def test_list_rooms_for_player_empty_when_none_joined(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)

    response = app.resolve(make_event("GET", "/players/nobody/rooms"), lambda_context)

    assert response["statusCode"] == 200
    assert json.loads(response["body"])["rooms"] == []


def test_set_hidden_removes_room_from_players_list(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)
    room = _create_room(repository)

    response = app.resolve(
        make_event("PUT", f"/rooms/{room.code}/players/{CREATOR_ID}/hidden", body={"hidden": True}),
        lambda_context,
    )
    assert response["statusCode"] == 200

    listed = app.resolve(make_event("GET", f"/players/{CREATOR_ID}/rooms"), lambda_context)
    assert json.loads(listed["body"])["rooms"] == []


def test_set_hidden_defaults_to_true_without_a_body(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)
    room = _create_room(repository)

    response = app.resolve(
        make_event("PUT", f"/rooms/{room.code}/players/{CREATOR_ID}/hidden"), lambda_context
    )

    assert response["statusCode"] == 200
    listed = app.resolve(make_event("GET", f"/players/{CREATOR_ID}/rooms"), lambda_context)
    assert json.loads(listed["body"])["rooms"] == []


def test_set_hidden_non_member_returns_403(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)
    room = _create_room(repository)

    response = app.resolve(
        make_event("PUT", f"/rooms/{room.code}/players/stranger/hidden", body={"hidden": True}),
        lambda_context,
    )

    assert response["statusCode"] == 403


def test_close_room_by_creator_returns_204(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)
    room = _create_room(repository)
    repository.join_room(room.code, GameMode.COOP, "alice", "Alice")

    response = app.resolve(
        make_event("DELETE", f"/rooms/{room.code}", body={"player_id": CREATOR_ID}),
        lambda_context,
    )

    assert response["statusCode"] == 204
    follow_up = app.resolve(make_event("GET", f"/rooms/{room.code}"), lambda_context)
    assert follow_up["statusCode"] == 404


def test_close_room_by_non_creator_returns_403(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)
    room = _create_room(repository)
    repository.join_room(room.code, GameMode.COOP, "alice", "Alice")

    response = app.resolve(
        make_event("DELETE", f"/rooms/{room.code}", body={"player_id": "alice"}),
        lambda_context,
    )

    assert response["statusCode"] == 403


def test_close_room_unknown_room_returns_404(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)

    response = app.resolve(
        make_event("DELETE", "/rooms/ZZZZZZ", body={"player_id": CREATOR_ID}),
        lambda_context,
    )

    assert response["statusCode"] == 404


def test_get_room_returns_state(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)
    room = _create_room(repository, GameMode.COMPETITIVE)
    repository.join_room(room.code, GameMode.COMPETITIVE, "alice", "Alice")

    response = app.resolve(make_event("GET", f"/rooms/{room.code}"), lambda_context)

    assert response["statusCode"] == 200
    body = json.loads(response["body"])
    assert body["open_slots"] == 2
    assert len(body["players"]) == 2
    assert body["created_by"] == CREATOR_ID
    assert body["started"] is False


def test_get_room_unknown_code_returns_404(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)

    response = app.resolve(make_event("GET", "/rooms/ZZZZZZ"), lambda_context)

    assert response["statusCode"] == 404


def test_submit_guess_returns_score(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)
    room = _create_room(repository, GameMode.COMPETITIVE)
    seed = room.seed_guesses[0]

    response = app.resolve(
        make_event(
            "POST",
            f"/rooms/{room.code}/guesses",
            body={"player_id": CREATOR_ID, "sequence": seed.sequence},
        ),
        lambda_context,
    )

    assert response["statusCode"] == 201
    body = json.loads(response["body"])
    assert body["colors_correct"] == seed.colors_correct
    assert body["correct_spot"] == seed.correct_spot


def test_submit_guess_non_member_returns_403(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)
    room = _create_room(repository, GameMode.COMPETITIVE)

    response = app.resolve(
        make_event(
            "POST",
            f"/rooms/{room.code}/guesses",
            body={"player_id": "stranger", "sequence": [1, 2, 3, 4]},
        ),
        lambda_context,
    )

    assert response["statusCode"] == 403


def test_submit_guess_wrong_length_returns_400(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)
    room = _create_room(repository, GameMode.COMPETITIVE)

    response = app.resolve(
        make_event(
            "POST",
            f"/rooms/{room.code}/guesses",
            body={"player_id": CREATOR_ID, "sequence": [1, 2, 3]},
        ),
        lambda_context,
    )

    assert response["statusCode"] == 400


def test_exhausting_guesses_marks_room_complete(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)
    room = _create_room(repository, GameMode.COMPETITIVE, max_guesses=1)
    answer = repository.get_room(room.code, reveal_answer=True).answer
    wrong = [(v % 6) + 1 for v in answer]  # cyclic shift - guaranteed to differ everywhere

    response = app.resolve(
        make_event(
            "POST",
            f"/rooms/{room.code}/guesses",
            body={"player_id": CREATOR_ID, "sequence": wrong},
        ),
        lambda_context,
    )
    assert response["statusCode"] == 201

    state = app.resolve(make_event("GET", f"/rooms/{room.code}"), lambda_context)
    body = json.loads(state["body"])
    assert body["is_complete"] is True
    assert body["results"][0]["solved"] is False


def test_start_room_by_creator_returns_started_state(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)
    room = _create_room(repository)

    response = app.resolve(
        make_event("POST", f"/rooms/{room.code}/start", body={"player_id": CREATOR_ID}),
        lambda_context,
    )

    assert response["statusCode"] == 200
    body = json.loads(response["body"])
    assert body["started"] is True
    assert body["started_at"] is not None


def test_start_room_by_non_creator_returns_403(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)
    room = _create_room(repository)
    repository.join_room(room.code, GameMode.COOP, "alice", "Alice")

    response = app.resolve(
        make_event("POST", f"/rooms/{room.code}/start", body={"player_id": "alice"}), lambda_context
    )

    assert response["statusCode"] == 403


def test_join_after_start_returns_409(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)
    room = _create_room(repository)
    repository.start_room(room.code, CREATOR_ID)

    response = app.resolve(
        make_event(
            "POST",
            f"/rooms/{room.code}/players",
            body={"mode": "coop", "player_id": "alice", "display_name": "Alice"},
        ),
        lambda_context,
    )

    assert response["statusCode"] == 409


def test_create_room_hides_answer_without_debug_header(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)

    response = app.resolve(
        make_event(
            "POST",
            "/rooms",
            body={"mode": "coop", "player_id": CREATOR_ID, "display_name": CREATOR_NAME},
        ),
        lambda_context,
    )

    assert json.loads(response["body"])["answer"] is None


def test_get_room_reveals_answer_with_debug_header_in_dev(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)
    monkeypatch.setenv("STAGE", "dev")
    room = _create_room(repository, GameMode.COMPETITIVE)

    response = app.resolve(
        make_event("GET", f"/rooms/{room.code}", headers={"X-Debug-Answer": "true"}),
        lambda_context,
    )

    body = json.loads(response["body"])
    assert body["answer"] is not None
    assert len(body["answer"]) == 4


def test_get_room_hides_answer_without_debug_header(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)
    monkeypatch.setenv("STAGE", "dev")
    room = _create_room(repository, GameMode.COMPETITIVE)

    response = app.resolve(make_event("GET", f"/rooms/{room.code}"), lambda_context)

    assert json.loads(response["body"])["answer"] is None


def test_start_room_reveals_answer_with_debug_header_in_dev(
    repository, lambda_context, monkeypatch
):
    monkeypatch.setattr(rooms_module, "repository", repository)
    monkeypatch.setenv("STAGE", "dev")
    room = _create_room(repository, GameMode.COOP)

    response = app.resolve(
        make_event(
            "POST",
            f"/rooms/{room.code}/start",
            body={"player_id": CREATOR_ID},
            headers={"X-Debug-Answer": "true"},
        ),
        lambda_context,
    )

    body = json.loads(response["body"])
    assert body["answer"] is not None
    assert len(body["answer"]) == 4


def test_create_room_reveals_answer_with_debug_header_in_dev(
    repository, lambda_context, monkeypatch
):
    monkeypatch.setattr(rooms_module, "repository", repository)
    monkeypatch.setenv("STAGE", "dev")

    response = app.resolve(
        make_event(
            "POST",
            "/rooms",
            body={"mode": "coop", "player_id": CREATOR_ID, "display_name": CREATOR_NAME},
            headers={"X-Debug-Answer": "true"},
        ),
        lambda_context,
    )

    body = json.loads(response["body"])
    assert body["answer"] is not None
    assert len(body["answer"]) == 4


def test_create_room_debug_header_ignored_in_prod(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)
    monkeypatch.setenv("STAGE", "prod")

    response = app.resolve(
        make_event(
            "POST",
            "/rooms",
            body={"mode": "coop", "player_id": CREATOR_ID, "display_name": CREATOR_NAME},
            headers={"X-Debug-Answer": "true"},
        ),
        lambda_context,
    )

    assert json.loads(response["body"])["answer"] is None


def test_create_invite_requires_friendship(
    repository, players_repository, lambda_context, monkeypatch
):
    monkeypatch.setattr(rooms_module, "repository", repository)
    room = _create_room(repository, GameMode.COMPETITIVE)

    response = app.resolve(
        make_event(
            "POST",
            f"/rooms/{room.code}/invites",
            body={"player_id": CREATOR_ID, "friend_player_id": "bob"},
        ),
        lambda_context,
    )

    assert response["statusCode"] == 400


def test_create_invite_then_accept_joins_the_room(
    repository, players_repository, lambda_context, monkeypatch
):
    monkeypatch.setattr(rooms_module, "repository", repository)
    room = _create_room(repository, GameMode.COMPETITIVE)
    bob_code = players_repository.get_or_create_friend_code("bob")
    players_repository.add_friend(CREATOR_ID, bob_code, nickname="Bob")

    invite_response = app.resolve(
        make_event(
            "POST",
            f"/rooms/{room.code}/invites",
            body={"player_id": CREATOR_ID, "friend_player_id": "bob"},
        ),
        lambda_context,
    )
    assert invite_response["statusCode"] == 201

    bob_invites = app.resolve(make_event("GET", "/players/bob/invites"), lambda_context)
    assert [i["room_code"] for i in json.loads(bob_invites["body"])["invites"]] == [room.code]

    accept_response = app.resolve(
        make_event(
            "POST",
            f"/rooms/{room.code}/invites/bob/accept",
            body={"display_name": "Bobby"},
        ),
        lambda_context,
    )

    assert accept_response["statusCode"] == 201
    assert json.loads(accept_response["body"])["player_id"] == "bob"

    room_state = app.resolve(make_event("GET", f"/rooms/{room.code}"), lambda_context)
    body = json.loads(room_state["body"])
    assert "bob" in {p["player_id"] for p in body["players"]}
    assert body["invites"] == []


def test_decline_invite_does_not_join(repository, players_repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)
    room = _create_room(repository, GameMode.COMPETITIVE)
    bob_code = players_repository.get_or_create_friend_code("bob")
    players_repository.add_friend(CREATOR_ID, bob_code, nickname="Bob")
    app.resolve(
        make_event(
            "POST",
            f"/rooms/{room.code}/invites",
            body={"player_id": CREATOR_ID, "friend_player_id": "bob"},
        ),
        lambda_context,
    )

    response = app.resolve(
        make_event("POST", f"/rooms/{room.code}/invites/bob/decline"), lambda_context
    )

    assert response["statusCode"] == 204
    room_state = app.resolve(make_event("GET", f"/rooms/{room.code}"), lambda_context)
    body = json.loads(room_state["body"])
    assert "bob" not in {p["player_id"] for p in body["players"]}
    assert body["invites"] == []


def test_accept_unknown_invite_returns_404(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)
    room = _create_room(repository, GameMode.COMPETITIVE)

    response = app.resolve(
        make_event(
            "POST",
            f"/rooms/{room.code}/invites/bob/accept",
            body={"display_name": "Bobby"},
        ),
        lambda_context,
    )

    assert response["statusCode"] == 404
