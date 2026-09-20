from __future__ import annotations

import json
import os

from aws_lambda_powertools import Logger, Tracer
from aws_lambda_powertools.event_handler import APIGatewayHttpResolver, Response, content_types
from aws_lambda_powertools.utilities.typing import LambdaContext

from app.exceptions import PatternNotFoundError
from app.handlers.patterns import router as patterns_router

logger = Logger()
tracer = Tracer()

app = APIGatewayHttpResolver()
app.include_router(patterns_router)


@app.get("/health")
def health():
    # Unauthenticated by design (see template.yaml's HealthApi event) - health
    # checks and "what's actually deployed" checks shouldn't need credentials.
    return {
        "status": "ok",
        "version": os.environ.get("APP_VERSION", "dev"),
        "stage": os.environ.get("STAGE", "dev"),
    }


@app.exception_handler(PatternNotFoundError)
def handle_pattern_not_found(ex: PatternNotFoundError) -> Response:
    return Response(
        status_code=404,
        content_type=content_types.APPLICATION_JSON,
        body=json.dumps({"message": str(ex)}),
    )


@logger.inject_lambda_context(log_event=True)
@tracer.capture_lambda_handler
def handler(event: dict, context: LambdaContext) -> dict:
    return app.resolve(event, context)
