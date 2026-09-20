from __future__ import annotations

import hmac
import os

from aws_lambda_powertools import Logger
from aws_lambda_powertools.utilities.typing import LambdaContext

logger = Logger()

API_KEY_HEADER = "x-api-key"


def handler(event: dict, context: LambdaContext) -> dict:
    """HTTP API Lambda authorizer (payload format 2.0, simple response).

    HTTP APIs don't support the classic API Gateway "usage plan + API key"
    feature (that's REST API/v1 only) - this is the standard replacement:
    check a shared-secret header against the value deployed for this stage.
    """
    supplied = (event.get("headers") or {}).get(API_KEY_HEADER, "")
    expected = os.environ["API_KEY"]

    is_authorized = bool(supplied) and hmac.compare_digest(supplied, expected)
    if not is_authorized:
        logger.warning("Rejected request with missing or invalid API key")

    return {"isAuthorized": is_authorized}
