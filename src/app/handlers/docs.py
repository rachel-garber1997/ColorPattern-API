"""GET /docs (Swagger UI) and GET /openapi.json.

Both are unauthenticated (see the DocsApi/OpenApiSpecApi events in
template.yaml): a browser can't attach x-api-key when opening a page. Every
other route still needs the key - enter it under "Authorize" in Swagger UI.
The page is served from the API itself, so "Try it out" is same-origin and
needs no CORS configuration.
"""

from __future__ import annotations

import json
from functools import cache

from aws_lambda_powertools.event_handler import Response, content_types
from aws_lambda_powertools.event_handler.api_gateway import Router

from app.openapi_spec import build_openapi

router = Router()

SWAGGER_UI_VERSION = "5.17.14"
_CDN = f"https://cdn.jsdelivr.net/npm/swagger-ui-dist@{SWAGGER_UI_VERSION}"

# The spec's server is a localhost placeholder; the page points it at
# whatever origin served it, so the same page works deployed and under
# `make local`.
DOCS_HTML = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>ColorPattern API</title>
  <link rel="stylesheet" href="{_CDN}/swagger-ui.css">
</head>
<body>
  <div id="swagger-ui"></div>
  <script src="{_CDN}/swagger-ui-bundle.js"></script>
  <script>
    fetch("/openapi.json")
      .then((r) => r.json())
      .then((spec) => {{
        spec.servers = [{{ url: window.location.origin }}];
        window.ui = SwaggerUIBundle({{
          spec,
          dom_id: "#swagger-ui",
          deepLinking: true,
          persistAuthorization: true,
          displayRequestDuration: true,
        }});
      }});
  </script>
</body>
</html>
"""


@cache
def _spec_json() -> str:
    # Building the schemas is pure but not free - do it once per container.
    return json.dumps(build_openapi())


@router.get("/openapi.json")
def openapi_json():
    return Response(
        status_code=200, content_type=content_types.APPLICATION_JSON, body=_spec_json()
    )


@router.get("/docs")
def docs():
    return Response(status_code=200, content_type="text/html; charset=utf-8", body=DOCS_HTML)
