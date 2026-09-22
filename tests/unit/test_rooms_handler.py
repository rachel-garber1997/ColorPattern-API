import json

import app.handlers.rooms as rooms_module
from app.main import app
from app.models.room import GameMode


def make_event(method: str, path: str, body: dict | None = None, query: dict | None = None) -> dict:
    """Build a minimal API Gateway HTTP API (payload format 2.0) event."""
    query_string = "&".join(f"{k}={v}" for k, v in (query or {}).items())
    return {
        "version": "2.0",
        "routeKey": f"{method} {path}",
        "rawPath": path,
        "rawQueryString": query_string,
        "queryStringParameters": query or None,
        "headers": {"content-type": "application/json"},
        "requestContext": {"stage": "$default", "http": {"method": method, "path": path}},
        "isBase64Encoded": False,
        "body": json.dumps(body) if body is not None else None,
    }


def test_create_room_returns_room(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)

    response = app.resolve(
        make_event(
            "POST",
            "/rooms",
            body={"mode": "competitive", "sequence_length": 4, "color_pool_size": 6},
        ),
        lambda_context,
    )

    assert response["statusCode"] == 201
    body = json.loads(response["body"])
    assert len(body["code"]) == 6
    assert body["mode"] == "competitive"
    assert len(body["seed_guesses"]) == 4


def test_create_room_uses_defaults(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)

    response = app.resolve(make_event("POST", "/rooms", body={"mode": "coop"}), lambda_context)

    assert response["statusCode"] == 201
    body = json.loads(response["body"])
    assert body["sequence_length"] == 4
    assert body["color_pool_size"] == 6
    assert body["allow_repeats"] is True
    assert body["max_guesses"] == 10
    assert body["seed_guesses"] == []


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
            },
        ),
        lambda_context,
    )

    assert response["statusCode"] == 400


def test_create_room_rejects_max_guesses_above_cap(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)

    response = app.resolve(
        make_event("POST", "/rooms", body={"mode": "coop", "max_guesses": 51}), lambda_context
    )

    assert response["statusCode"] == 400


def test_create_room_invalid_mode_returns_400(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)

    response = app.resolve(
        make_event("POST", "/rooms", body={"mode": "not-a-real-mode"}), lambda_context
    )

    assert response["statusCode"] == 400


def test_join_room_returns_player(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)
    room = repository.create_room(GameMode.COOP, 4, 6, allow_repeats=True, max_guesses=10)

    response = app.resolve(
        make_event(
            "POST",
            f"/rooms/{room.code}/players",
            body={"player_id": "alice", "display_name": "Alice"},
        ),
        lambda_context,
    )

    assert response["statusCode"] == 201
    body = json.loads(response["body"])
    assert body["player_id"] == "alice"
    assert body["display_name"] == "Alice"


def test_join_room_missing_display_name_returns_400(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)
    room = repository.create_room(GameMode.COOP, 4, 6, allow_repeats=True, max_guesses=10)

    response = app.resolve(
        make_event("POST", f"/rooms/{room.code}/players", body={"player_id": "alice"}),
        lambda_context,
    )

    assert response["statusCode"] == 400


def test_join_full_room_returns_409(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)
    room = repository.create_room(GameMode.COOP, 4, 6, allow_repeats=True, max_guesses=10)
    for i in range(4):
        repository.join_room(room.code, f"p{i}", f"Player {i}")

    response = app.resolve(
        make_event(
            "POST",
            f"/rooms/{room.code}/players",
            body={"player_id": "p5", "display_name": "Player 5"},
        ),
        lambda_context,
    )

    assert response["statusCode"] == 409


def test_get_room_returns_state(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)
    room = repository.create_room(GameMode.COMPETITIVE, 4, 6, allow_repeats=True, max_guesses=10)
    repository.join_room(room.code, "alice", "Alice")

    response = app.resolve(make_event("GET", f"/rooms/{room.code}"), lambda_context)

    assert response["statusCode"] == 200
    body = json.loads(response["body"])
    assert body["open_slots"] == 3
    assert len(body["players"]) == 1


def test_get_room_unknown_code_returns_404(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)

    response = app.resolve(make_event("GET", "/rooms/ZZZZZZ"), lambda_context)

    assert response["statusCode"] == 404


def test_submit_guess_returns_score(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)
    room = repository.create_room(GameMode.COMPETITIVE, 4, 6, allow_repeats=True, max_guesses=10)
    repository.join_room(room.code, "alice", "Alice")
    seed = room.seed_guesses[0]

    response = app.resolve(
        make_event(
            "POST",
            f"/rooms/{room.code}/guesses",
            body={"player_id": "alice", "sequence": seed.sequence},
        ),
        lambda_context,
    )

    assert response["statusCode"] == 201
    body = json.loads(response["body"])
    assert body["colors_correct"] == seed.colors_correct
    assert body["correct_spot"] == seed.correct_spot


def test_submit_guess_non_member_returns_403(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(rooms_module, "repository", repository)
    room = repository.create_room(GameMode.COMPETITIVE, 4, 6, allow_repeats=True, max_guesses=10)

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
    room = repository.create_room(GameMode.COMPETITIVE, 4, 6, allow_repeats=True, max_guesses=10)
    repository.join_room(room.code, "alice", "Alice")

    response = app.resolve(
        make_event(
            "POST",
            f"/rooms/{room.code}/guesses",
            body={"player_id": "alice", "sequence": [1, 2, 3]},
        ),
        lambda_context,
    )

    assert response["statusCode"] == 400
