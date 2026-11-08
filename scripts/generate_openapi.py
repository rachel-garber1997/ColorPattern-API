"""Writes openapi.json at the repo root from src/app/openapi_spec.py.

Run with `make openapi` after changing a route or model, and commit the
result - tests/unit/test_openapi_spec.py fails while it's out of date.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from app.openapi_spec import build_openapi  # noqa: E402


def render() -> str:
    return json.dumps(build_openapi(), indent=2) + "\n"


if __name__ == "__main__":
    out = ROOT / "openapi.json"
    out.write_text(render())
    print(f"wrote {out.relative_to(ROOT)}")
