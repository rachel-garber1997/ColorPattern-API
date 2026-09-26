import json

import app.handlers.win_effects as win_effects_module
from app.main import app
from app.models.win_effect import WIN_EFFECT_CATALOG
from tests.unit.test_rooms_handler import make_event


def test_list_win_effects_includes_every_catalog_effect(lambda_context):
    response = app.resolve(make_event("GET", "/win-effects"), lambda_context)

    assert response["statusCode"] == 200
    body = json.loads(response["body"])
    assert {e["effect_id"] for e in body["win_effects"]} == {
        e.effect_id for e in WIN_EFFECT_CATALOG
    }


def test_get_equipped_win_effect_defaults_to_confetti(
    players_repository, lambda_context, monkeypatch
):
    monkeypatch.setattr(win_effects_module, "repository", players_repository)

    response = app.resolve(make_event("GET", "/players/alice/equipped-win-effect"), lambda_context)

    assert response["statusCode"] == 200
    assert json.loads(response["body"])["effect_id"] == "confetti"


def test_set_equipped_win_effect(players_repository, lambda_context, monkeypatch):
    monkeypatch.setattr(win_effects_module, "repository", players_repository)

    put_response = app.resolve(
        make_event("PUT", "/players/alice/equipped-win-effect", body={"effect_id": "fireworks"}),
        lambda_context,
    )
    get_response = app.resolve(
        make_event("GET", "/players/alice/equipped-win-effect"), lambda_context
    )

    assert put_response["statusCode"] == 200
    assert json.loads(get_response["body"])["effect_id"] == "fireworks"


def test_set_equipped_win_effect_rejects_unknown_effect_id(
    players_repository, lambda_context, monkeypatch
):
    monkeypatch.setattr(win_effects_module, "repository", players_repository)

    response = app.resolve(
        make_event("PUT", "/players/alice/equipped-win-effect", body={"effect_id": "lasers"}),
        lambda_context,
    )

    assert response["statusCode"] == 404
