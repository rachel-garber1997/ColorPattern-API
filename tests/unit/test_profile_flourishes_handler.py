import json

import app.handlers.profile_flourishes as profile_flourishes_module
from app.main import app
from app.models.profile_flourish import PROFILE_FLOURISH_CATALOG
from tests.unit.test_rooms_handler import make_event


def test_list_profile_flourishes_includes_every_catalog_entry(lambda_context):
    response = app.resolve(make_event("GET", "/profile-flourishes"), lambda_context)

    assert response["statusCode"] == 200
    body = json.loads(response["body"])
    assert {f["flourish_id"] for f in body["profile_flourishes"]} == {
        f.flourish_id for f in PROFILE_FLOURISH_CATALOG
    }


def test_get_equipped_flourish_defaults_to_none(players_repository, lambda_context, monkeypatch):
    monkeypatch.setattr(profile_flourishes_module, "repository", players_repository)

    response = app.resolve(make_event("GET", "/players/alice/equipped-flourish"), lambda_context)

    assert response["statusCode"] == 200
    assert json.loads(response["body"])["flourish_id"] == "none"


def test_set_equipped_flourish(players_repository, lambda_context, monkeypatch):
    monkeypatch.setattr(profile_flourishes_module, "repository", players_repository)

    put_response = app.resolve(
        make_event("PUT", "/players/alice/equipped-flourish", body={"flourish_id": "crown"}),
        lambda_context,
    )
    get_response = app.resolve(
        make_event("GET", "/players/alice/equipped-flourish"), lambda_context
    )

    assert put_response["statusCode"] == 200
    assert json.loads(get_response["body"])["flourish_id"] == "crown"


def test_set_equipped_flourish_rejects_unknown_flourish_id(
    players_repository, lambda_context, monkeypatch
):
    monkeypatch.setattr(profile_flourishes_module, "repository", players_repository)

    response = app.resolve(
        make_event("PUT", "/players/alice/equipped-flourish", body={"flourish_id": "halo"}),
        lambda_context,
    )

    assert response["statusCode"] == 404


def test_get_equipped_flourish_has_no_ownership_check(
    players_repository, lambda_context, monkeypatch
):
    # A flourish is meant to be visible to other players - reading someone
    # else's equipped flourish by player_id must work, not be blocked.
    monkeypatch.setattr(profile_flourishes_module, "repository", players_repository)
    app.resolve(
        make_event("PUT", "/players/alice/equipped-flourish", body={"flourish_id": "wave"}),
        lambda_context,
    )

    response = app.resolve(make_event("GET", "/players/alice/equipped-flourish"), lambda_context)

    assert json.loads(response["body"])["flourish_id"] == "wave"
