import json

import app.handlers.themes as themes_module
from app.main import app
from app.models.theme import COLOR_SLOT_COUNT, THEME_CATALOG
from tests.unit.test_rooms_handler import make_event


def test_list_themes_includes_every_catalog_theme(lambda_context):
    response = app.resolve(make_event("GET", "/themes"), lambda_context)

    assert response["statusCode"] == 200
    body = json.loads(response["body"])
    assert {t["theme_id"] for t in body["themes"]} == {t.theme_id for t in THEME_CATALOG}


def test_every_theme_has_one_icon_per_color_slot(lambda_context):
    response = app.resolve(make_event("GET", "/themes"), lambda_context)

    body = json.loads(response["body"])
    for theme in body["themes"]:
        assert len(theme["icons"]) == COLOR_SLOT_COUNT


def test_non_classic_themes_use_a_distinct_icon_per_slot(lambda_context):
    # The whole point of these themes is that no two pegs look alike - a
    # theme that repeats an icon defeats that.
    response = app.resolve(make_event("GET", "/themes"), lambda_context)

    body = json.loads(response["body"])
    for theme in body["themes"]:
        if theme["theme_id"] == "classic":
            continue
        assert len(set(theme["icons"])) == COLOR_SLOT_COUNT


def test_get_equipped_theme_defaults_to_classic(players_repository, lambda_context, monkeypatch):
    monkeypatch.setattr(themes_module, "repository", players_repository)

    response = app.resolve(make_event("GET", "/players/alice/equipped-theme"), lambda_context)

    assert response["statusCode"] == 200
    assert json.loads(response["body"])["theme_id"] == "classic"


def test_set_equipped_theme(players_repository, lambda_context, monkeypatch):
    monkeypatch.setattr(themes_module, "repository", players_repository)

    put_response = app.resolve(
        make_event("PUT", "/players/alice/equipped-theme", body={"theme_id": "cosmic"}),
        lambda_context,
    )
    get_response = app.resolve(make_event("GET", "/players/alice/equipped-theme"), lambda_context)

    assert put_response["statusCode"] == 200
    assert json.loads(get_response["body"])["theme_id"] == "cosmic"


def test_set_equipped_theme_rejects_unknown_theme_id(
    players_repository, lambda_context, monkeypatch
):
    monkeypatch.setattr(themes_module, "repository", players_repository)

    response = app.resolve(
        make_event("PUT", "/players/alice/equipped-theme", body={"theme_id": "star-wars"}),
        lambda_context,
    )

    assert response["statusCode"] == 404
