import json
import re
from pathlib import Path

from app.openapi_spec import ROUTES, build_openapi

ROOT = Path(__file__).resolve().parents[2]
ROUTE_DECORATOR = re.compile(r'@(?:router|app)\.(get|post|put|delete|patch)\("([^"]+)"')


def _routes_in_handlers() -> set[tuple[str, str]]:
    found = set()
    for path in [ROOT / "src/app/main.py", *sorted((ROOT / "src/app/handlers").glob("*.py"))]:
        for method, route in ROUTE_DECORATOR.findall(path.read_text()):
            found.add((method.upper(), route))
    return found


def test_every_handler_route_is_documented():
    documented = {(r.method, r.path) for r in ROUTES}
    handlers = _routes_in_handlers()
    assert handlers - documented == set(), "add these routes to app/openapi_spec.py"
    assert documented - handlers == set(), "these documented routes no longer exist"


def test_no_route_documented_twice():
    keys = [(r.method, r.path) for r in ROUTES]
    assert len(keys) == len(set(keys))


def test_committed_openapi_json_is_current():
    committed = ROOT / "openapi.json"
    assert committed.exists(), "run `make openapi` and commit openapi.json"
    assert json.loads(committed.read_text()) == build_openapi(), (
        "openapi.json is out of date - run `make openapi` and commit the result"
    )
