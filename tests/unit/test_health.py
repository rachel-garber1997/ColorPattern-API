import json

from app.main import app


def test_health_returns_ok(lambda_context):
    event = {
        "version": "2.0",
        "routeKey": "GET /health",
        "rawPath": "/health",
        "rawQueryString": "",
        "headers": {},
        "requestContext": {"stage": "$default", "http": {"method": "GET", "path": "/health"}},
        "isBase64Encoded": False,
        "body": None,
    }

    response = app.resolve(event, lambda_context)

    assert response["statusCode"] == 200
    body = json.loads(response["body"])
    assert body["status"] == "ok"
    assert "version" in body
    assert "stage" in body
