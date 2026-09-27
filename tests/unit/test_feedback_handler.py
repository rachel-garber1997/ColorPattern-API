import os

from boto3.dynamodb.conditions import Key

import app.handlers.feedback as feedback_module
from app.main import app
from tests.unit.test_rooms_handler import make_event


def test_submit_feedback(feedback_repository, dynamodb_resource, lambda_context, monkeypatch):
    monkeypatch.setattr(feedback_module, "repository", feedback_repository)

    response = app.resolve(
        make_event(
            "POST",
            "/players/alice/feedback",
            body={"category": "bug", "message": "The board freezes after a win."},
        ),
        lambda_context,
    )

    assert response["statusCode"] == 201
    table = dynamodb_resource.Table(os.environ["TABLE_NAME"])
    items = table.query(KeyConditionExpression=Key("PK").eq("FEEDBACK")).get("Items", [])
    assert len(items) == 1
    assert items[0]["player_id"] == "alice"
    assert items[0]["category"] == "bug"


def test_submit_feedback_accepts_feature_request(feedback_repository, lambda_context, monkeypatch):
    monkeypatch.setattr(feedback_module, "repository", feedback_repository)

    response = app.resolve(
        make_event(
            "POST",
            "/players/alice/feedback",
            body={"category": "feature_request", "message": "Add a dark mode."},
        ),
        lambda_context,
    )

    assert response["statusCode"] == 201


def test_submit_feedback_rejects_unknown_category(feedback_repository, lambda_context, monkeypatch):
    monkeypatch.setattr(feedback_module, "repository", feedback_repository)

    response = app.resolve(
        make_event(
            "POST",
            "/players/alice/feedback",
            body={"category": "complaint", "message": "Hmm"},
        ),
        lambda_context,
    )

    assert response["statusCode"] == 400


def test_submit_feedback_rejects_empty_message(feedback_repository, lambda_context, monkeypatch):
    monkeypatch.setattr(feedback_module, "repository", feedback_repository)

    response = app.resolve(
        make_event("POST", "/players/alice/feedback", body={"category": "bug", "message": ""}),
        lambda_context,
    )

    assert response["statusCode"] == 400


def test_submit_feedback_rejects_missing_category(feedback_repository, lambda_context, monkeypatch):
    monkeypatch.setattr(feedback_module, "repository", feedback_repository)

    response = app.resolve(
        make_event("POST", "/players/alice/feedback", body={"message": "No category given"}),
        lambda_context,
    )

    assert response["statusCode"] == 400
