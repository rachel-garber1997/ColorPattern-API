import json

from app.main import app
from app.openapi_spec import build_openapi


def _get(path, lambda_context):
    event = {
        "version": "2.0",
        "routeKey": f"GET {path}",
        "rawPath": path,
        "rawQueryString": "",
        "headers": {},
        "requestContext": {"stage": "$default", "http": {"method": "GET", "path": path}},
        "isBase64Encoded": False,
        "body": None,
    }
    return app.resolve(event, lambda_context)


def test_openapi_json_serves_the_spec(lambda_context):
    response = _get("/openapi.json", lambda_context)

    assert response["statusCode"] == 200
    assert response["headers"]["Content-Type"] == "application/json"
    assert json.loads(response["body"]) == build_openapi()


def test_docs_serves_swagger_ui(lambda_context):
    response = _get("/docs", lambda_context)

    assert response["statusCode"] == 200
    assert response["headers"]["Content-Type"].startswith("text/html")
    assert "SwaggerUIBundle" in response["body"]
    assert 'fetch("/openapi.json")' in response["body"]
