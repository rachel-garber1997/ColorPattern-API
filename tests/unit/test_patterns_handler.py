import json

import app.handlers.patterns as patterns_module
from app.main import app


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


def test_create_then_get_pattern(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(patterns_module, "repository", repository)

    create_response = app.resolve(
        make_event("POST", "/patterns", body={"name": "Widget", "description": "desc"}),
        lambda_context,
    )
    assert create_response["statusCode"] == 201
    created = json.loads(create_response["body"])
    assert created["name"] == "Widget"

    get_response = app.resolve(make_event("GET", f"/patterns/{created['id']}"), lambda_context)
    assert get_response["statusCode"] == 200
    assert json.loads(get_response["body"])["id"] == created["id"]


def test_get_missing_pattern_returns_404(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(patterns_module, "repository", repository)

    response = app.resolve(make_event("GET", "/patterns/does-not-exist"), lambda_context)

    assert response["statusCode"] == 404


def test_create_pattern_rejects_invalid_payload(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(patterns_module, "repository", repository)

    event = make_event("POST", "/patterns", body={"description": "no name"})
    response = app.resolve(event, lambda_context)

    assert response["statusCode"] == 400


def test_list_patterns(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(patterns_module, "repository", repository)
    app.resolve(make_event("POST", "/patterns", body={"name": "A"}), lambda_context)
    app.resolve(make_event("POST", "/patterns", body={"name": "B"}), lambda_context)

    response = app.resolve(make_event("GET", "/patterns"), lambda_context)

    assert response["statusCode"] == 200
    assert len(json.loads(response["body"])["patterns"]) == 2


def test_delete_pattern(repository, lambda_context, monkeypatch):
    monkeypatch.setattr(patterns_module, "repository", repository)
    created = json.loads(
        app.resolve(make_event("POST", "/patterns", body={"name": "Widget"}), lambda_context)[
            "body"
        ]
    )

    delete_response = app.resolve(
        make_event("DELETE", f"/patterns/{created['id']}"), lambda_context
    )
    assert delete_response["statusCode"] == 204

    get_response = app.resolve(make_event("GET", f"/patterns/{created['id']}"), lambda_context)
    assert get_response["statusCode"] == 404
