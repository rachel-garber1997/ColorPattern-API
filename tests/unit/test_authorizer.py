from app.authorizer import handler


def make_event(headers: dict) -> dict:
    return {"headers": headers}


def test_correct_api_key_is_authorized(lambda_context):
    result = handler(make_event({"x-api-key": "test-api-key"}), lambda_context)
    assert result == {"isAuthorized": True}


def test_wrong_api_key_is_rejected(lambda_context):
    result = handler(make_event({"x-api-key": "wrong-key"}), lambda_context)
    assert result == {"isAuthorized": False}


def test_missing_api_key_is_rejected(lambda_context):
    result = handler(make_event({}), lambda_context)
    assert result == {"isAuthorized": False}
