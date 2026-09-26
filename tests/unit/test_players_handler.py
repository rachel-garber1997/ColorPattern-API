import json

import app.handlers.players as players_module
from app.main import app
from tests.unit.test_rooms_handler import make_event


def test_register_device_token(players_repository, lambda_context, monkeypatch):
    monkeypatch.setattr(players_module, "repository", players_repository)

    response = app.resolve(
        make_event(
            "POST",
            "/players/alice/device-token",
            body={"device_token": "device-token-1", "environment": "sandbox"},
        ),
        lambda_context,
    )

    assert response["statusCode"] == 201


def test_register_device_token_rejects_unknown_environment(
    players_repository, lambda_context, monkeypatch
):
    monkeypatch.setattr(players_module, "repository", players_repository)

    response = app.resolve(
        make_event(
            "POST",
            "/players/alice/device-token",
            body={"device_token": "device-token-1", "environment": "carrier-pigeon"},
        ),
        lambda_context,
    )

    assert response["statusCode"] == 400


def test_get_friend_code_is_stable(players_repository, lambda_context, monkeypatch):
    monkeypatch.setattr(players_module, "repository", players_repository)

    first = app.resolve(make_event("POST", "/players/alice/friend-code"), lambda_context)
    second = app.resolve(make_event("POST", "/players/alice/friend-code"), lambda_context)

    assert first["statusCode"] == 200
    assert second["statusCode"] == 200
    assert json.loads(first["body"])["friend_code"] == json.loads(second["body"])["friend_code"]


def test_regenerate_friend_code_invalidates_the_old_one(
    players_repository, lambda_context, monkeypatch
):
    monkeypatch.setattr(players_module, "repository", players_repository)
    old_code = json.loads(
        app.resolve(make_event("POST", "/players/alice/friend-code"), lambda_context)["body"]
    )["friend_code"]

    response = app.resolve(
        make_event("POST", "/players/alice/friend-code/regenerate"), lambda_context
    )

    assert response["statusCode"] == 200
    new_code = json.loads(response["body"])["friend_code"]
    assert new_code != old_code

    old_code_response = app.resolve(
        make_event(
            "POST", "/players/bob/friends", body={"friend_code": old_code, "nickname": "Alice"}
        ),
        lambda_context,
    )
    assert old_code_response["statusCode"] == 404

    new_code_response = app.resolve(
        make_event(
            "POST", "/players/bob/friends", body={"friend_code": new_code, "nickname": "Alice"}
        ),
        lambda_context,
    )
    assert new_code_response["statusCode"] == 201


def test_add_friend_creates_mutual_friendship(players_repository, lambda_context, monkeypatch):
    monkeypatch.setattr(players_module, "repository", players_repository)
    code = json.loads(
        app.resolve(make_event("POST", "/players/alice/friend-code"), lambda_context)["body"]
    )["friend_code"]

    response = app.resolve(
        make_event("POST", "/players/bob/friends", body={"friend_code": code, "nickname": "Alice"}),
        lambda_context,
    )

    assert response["statusCode"] == 201
    body = json.loads(response["body"])
    assert body["player_id"] == "alice"
    assert body["nickname"] == "Alice"

    alice_list = app.resolve(make_event("GET", "/players/alice/friends"), lambda_context)
    assert [f["player_id"] for f in json.loads(alice_list["body"])["friends"]] == ["bob"]


def test_add_friend_unknown_code_returns_404(players_repository, lambda_context, monkeypatch):
    monkeypatch.setattr(players_module, "repository", players_repository)

    response = app.resolve(
        make_event("POST", "/players/bob/friends", body={"friend_code": "ZZZZZZ", "nickname": "X"}),
        lambda_context,
    )

    assert response["statusCode"] == 404


def test_add_friend_self_code_returns_400(players_repository, lambda_context, monkeypatch):
    monkeypatch.setattr(players_module, "repository", players_repository)
    code = json.loads(
        app.resolve(make_event("POST", "/players/alice/friend-code"), lambda_context)["body"]
    )["friend_code"]

    response = app.resolve(
        make_event("POST", "/players/alice/friends", body={"friend_code": code, "nickname": "Me"}),
        lambda_context,
    )

    assert response["statusCode"] == 400


def test_add_friend_rejects_unknown_fields(players_repository, lambda_context, monkeypatch):
    monkeypatch.setattr(players_module, "repository", players_repository)
    code = json.loads(
        app.resolve(make_event("POST", "/players/alice/friend-code"), lambda_context)["body"]
    )["friend_code"]

    response = app.resolve(
        make_event(
            "POST",
            "/players/bob/friends",
            body={"friend_code": code, "nickname": "Alice", "extra": "nope"},
        ),
        lambda_context,
    )

    assert response["statusCode"] == 400


def test_list_friends_empty_when_none_added(players_repository, lambda_context, monkeypatch):
    monkeypatch.setattr(players_module, "repository", players_repository)

    response = app.resolve(make_event("GET", "/players/alice/friends"), lambda_context)

    assert response["statusCode"] == 200
    assert json.loads(response["body"])["friends"] == []


def test_rename_friend(players_repository, lambda_context, monkeypatch):
    monkeypatch.setattr(players_module, "repository", players_repository)
    code = json.loads(
        app.resolve(make_event("POST", "/players/alice/friend-code"), lambda_context)["body"]
    )["friend_code"]
    app.resolve(
        make_event("POST", "/players/bob/friends", body={"friend_code": code, "nickname": "Alice"}),
        lambda_context,
    )

    response = app.resolve(
        make_event("PUT", "/players/bob/friends/alice", body={"nickname": "Ali"}),
        lambda_context,
    )

    assert response["statusCode"] == 200
    assert json.loads(response["body"])["nickname"] == "Ali"


def test_rename_unknown_friend_returns_404(players_repository, lambda_context, monkeypatch):
    monkeypatch.setattr(players_module, "repository", players_repository)

    response = app.resolve(
        make_event("PUT", "/players/bob/friends/nobody", body={"nickname": "Whoever"}),
        lambda_context,
    )

    assert response["statusCode"] == 404


def test_remove_friend(players_repository, lambda_context, monkeypatch):
    monkeypatch.setattr(players_module, "repository", players_repository)
    code = json.loads(
        app.resolve(make_event("POST", "/players/alice/friend-code"), lambda_context)["body"]
    )["friend_code"]
    app.resolve(
        make_event("POST", "/players/bob/friends", body={"friend_code": code, "nickname": "Alice"}),
        lambda_context,
    )

    response = app.resolve(make_event("DELETE", "/players/bob/friends/alice"), lambda_context)

    assert response["statusCode"] == 204
    bob_listed = app.resolve(make_event("GET", "/players/bob/friends"), lambda_context)
    assert json.loads(bob_listed["body"])["friends"] == []
    # Removal is mutual - alice loses bob too, not just bob losing alice.
    alice_listed = app.resolve(make_event("GET", "/players/alice/friends"), lambda_context)
    assert json.loads(alice_listed["body"])["friends"] == []
