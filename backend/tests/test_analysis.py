"""Static analysis: per-file facts and the linked code graph.

The farmshop fixture is checked against a hand-written answer key (farmshop_expected.json); the
smaller cases below pin down individual language rules, including what must NOT become an edge.
"""

import json
from pathlib import Path

import pytest

from app.analysis.extract import extract_facts
from app.analysis.facts import FileFacts
from app.analysis.graph import CodeGraph, build_graph, is_test_path, tsconfig_aliases
from app.analysis.python_facts import python_facts
from app.analysis.ts_facts import ts_facts
from app.ingestion.languages import detect_language

FIXTURE = Path(__file__).parent / "fixtures" / "farmshop"
EXPECTED = json.loads((Path(__file__).parent / "fixtures" / "farmshop_expected.json").read_text())


def fixture_paths() -> list[Path]:
    return sorted(p for p in FIXTURE.rglob("*") if p.is_file() and "__pycache__" not in p.parts)


def analyze(files: dict[str, str], configs: dict[str, str] | None = None) -> CodeGraph:
    facts: dict[str, FileFacts] = {}
    for path, content in files.items():
        language = detect_language(path)
        if language and (f := extract_facts(path, language, content)) is not None:
            facts[path] = f
    return build_graph(facts, configs)


def edges(graph: CodeGraph, kind: str) -> set[tuple[str, str]]:
    return {(e.source, e.target) for e in graph.edges if e.kind == kind}


@pytest.fixture(scope="module")
def farmshop() -> CodeGraph:
    files = {p.relative_to(FIXTURE).as_posix(): p.read_text() for p in fixture_paths()}
    return analyze(files)


# The answer key


def test_finds_the_expected_definitions(farmshop: CodeGraph) -> None:
    for path, qualnames in EXPECTED["symbols"].items():
        found = {s.qualname for p, s in farmshop.symbols.values() if p == path}
        assert set(qualnames) <= found, path


def test_definitions_keep_exact_line_ranges(farmshop: CodeGraph) -> None:
    _, register = farmshop.symbols["sym:backend/app/services/registration.py#register"]
    assert (register.start_line, register.end_line) == (10, 15)
    assert (
        register.signature
        == "def register(db: Session, name: str, phone: str, cooperative_id: int) -> Farmer"
    )
    assert register.doc == "Create a farmer and welcome them by SMS."
    _, handler = farmshop.symbols["sym:backend/app/api/farmers.py#register_farmer"]
    assert handler.start_line == 19  # the decorator line: the route is part of the definition


def test_models_and_tables(farmshop: CodeGraph) -> None:
    for key, table in EXPECTED["models"].items():
        assert farmshop.models[f"sym:{key}"] == table


def test_routes_have_full_paths_and_handlers(farmshop: CodeGraph) -> None:
    routes = {key.removeprefix("route:"): node.handler for key, node in farmshop.routes.items()}
    assert routes == {route: f"sym:{handler}" for route, handler in EXPECTED["routes"].items()}


@pytest.mark.parametrize("kind", sorted(EXPECTED["confirmed_edges"]))
def test_confirmed_edges(farmshop: CodeGraph, kind: str) -> None:
    found = {(e.source, e.target) for e in farmshop.edges if e.kind == kind and e.confidence == "confirmed"}
    missing = {tuple(pair) for pair in EXPECTED["confirmed_edges"][kind]} - found
    assert not missing


def test_frontend_requests_are_matched_to_routes_as_inferences(farmshop: CodeGraph) -> None:
    found = {
        (e.source, e.target)
        for e in farmshop.edges
        if e.kind == "http_request" and e.confidence == "inferred"
    }
    assert found == {tuple(pair) for pair in EXPECTED["inferred_edges"]["http_request"]}
    unmatched = [(u.caller, f"{u.method} {u.url}") for u in farmshop.unmatched_requests]
    assert unmatched == [tuple(pair) for pair in EXPECTED["unmatched_http_requests"]]


def test_entry_points(farmshop: CodeGraph) -> None:
    assert sorted({path for path, *_ in farmshop.entry_points}) == EXPECTED["entry_points"]


def test_every_edge_cites_a_real_line(farmshop: CodeGraph) -> None:
    lines = {p.relative_to(FIXTURE).as_posix(): p.read_text().count("\n") + 1 for p in fixture_paths()}
    for edge in farmshop.edges:
        assert 1 <= edge.line <= lines[edge.path], edge


def test_library_calls_are_not_edges(farmshop: CodeGraph) -> None:
    # sqlalchemy, re, fastapi, react: used everywhere, never linked as code relationships.
    targets = {e.target for e in farmshop.edges if e.kind in ("calls", "references")}
    assert all(t.startswith("sym:") for t in targets)
    assert not any("re.sub" in (e.detail or "") for e in farmshop.edges)


# Python rules


def test_python_relative_imports_aliases_and_methods() -> None:
    graph = analyze(
        {
            "pkg/__init__.py": "",
            "pkg/store.py": (
                "class Store:\n"
                "    def save(self, x):\n"
                "        return self.validate(x)\n"
                "    def validate(self, x):\n"
                "        return x\n"
                "    @classmethod\n"
                "    def open(cls):\n"
                "        return cls()\n"
            ),
            "pkg/service.py": (
                "from . import store as st\n"
                "from .store import Store as S\n"
                "def handle():\n"
                "    S.open()\n"
                "    return st.Store().save(1)\n"
            ),
        }
    )
    calls = edges(graph, "calls")
    assert ("sym:pkg/store.py#Store.save", "sym:pkg/store.py#Store.validate") in calls
    assert ("sym:pkg/service.py#handle", "sym:pkg/store.py#Store.open") in calls
    assert ("sym:pkg/service.py#handle", "sym:pkg/store.py#Store") in calls
    assert ("file:pkg/service.py", "file:pkg/store.py") in edges(graph, "imports")


def test_python_unresolvable_calls_add_nothing() -> None:
    graph = analyze(
        {
            "a.py": "import json\nfrom thirdparty import magic\ndef f(x):\n    json.dumps(x)\n    magic(x)\n    x.compute()\n"
        }
    )
    assert edges(graph, "calls") == set()
    assert ("file:a.py", "ext:thirdparty") in edges(graph, "imports_external")
    assert not any(t == "ext:json" for _, t in edges(graph, "imports_external"))  # stdlib


def test_python_unique_method_name_is_an_inference() -> None:
    graph = analyze(
        {
            "store.py": "class VectorStore:\n    def upsert_points(self, p):\n        pass\n",
            "job.py": "def run(deps):\n    deps.store.upsert_points([])\n    deps.db.commit()\n",
        }
    )
    inferred = [e for e in graph.edges if e.kind == "calls"]
    assert [(e.target, e.confidence) for e in inferred] == [
        ("sym:store.py#VectorStore.upsert_points", "inferred")
    ]


def test_flask_routes_django_models_and_settings_fields() -> None:
    graph = analyze(
        {
            "web.py": (
                "from flask import Blueprint\n"
                "bp = Blueprint('farm', __name__, url_prefix='/farm')\n"
                "@bp.route('/items', methods=['GET', 'POST'])\n"
                "def items():\n"
                "    return []\n"
            ),
            "models.py": (
                "from django.db import models\n"
                "class Owner(models.Model):\n"
                "    name = models.CharField(max_length=10)\n"
                "class Pet(models.Model):\n"
                "    owner = models.ForeignKey(Owner, on_delete=models.CASCADE)\n"
            ),
            "config.py": (
                "from pydantic_settings import BaseSettings\n"
                "class Settings(BaseSettings):\n"
                "    database_url: str = 'sqlite://'\n"
                "    model_config = {}\n"
            ),
            "run.py": "import os\nif __name__ == '__main__':\n    print(os.environ.get('MODE'))\n",
        }
    )
    assert {"route:GET /farm/items", "route:POST /farm/items"} <= set(graph.routes)
    assert ("sym:models.py#Pet", "sym:models.py#Owner") in edges(graph, "model_relation")
    assert ("sym:config.py#Settings", "env:DATABASE_URL") in edges(graph, "reads_env")
    assert ("file:run.py", "env:MODE") in edges(graph, "reads_env")
    assert ("run.py", "main_guard") in {(p, k) for p, k, *_ in graph.entry_points}


def test_python_syntax_errors_are_reported_not_fatal() -> None:
    facts = python_facts("broken.py", "def f(:\n")
    assert facts.error and facts.symbols == []


# JavaScript / TypeScript rules


def test_ts_default_exports_aliases_and_reexports() -> None:
    graph = analyze(
        {
            "web/src/lib/api.ts": "export default function request(path: string) { return fetch(path) }\n",
            "web/src/lib/index.ts": "export { default as request } from './api'\n",
            "web/src/page.tsx": "import { request } from '@/lib'\nexport function Page() { request('/api/x'); return null }\n",
        },
        configs={"web/tsconfig.json": '{"compilerOptions": {"paths": {"@/*": ["./src/*"]}}} // comment'},
    )
    assert ("sym:web/src/page.tsx#Page", "sym:web/src/lib/api.ts#request") in edges(graph, "calls")


def test_ts_express_routes_axios_and_env() -> None:
    graph = analyze(
        {
            "server/app.js": (
                "const express = require('express')\n"
                "import express2 from 'express'\n"
                "const app = express2()\n"
                "function list(req, res) { res.json([]) }\n"
                "app.get('/api/items/:id', list)\n"
                "app.post('/api/items', (req, res) => { save(req.body) })\n"
                "function save(x) { return process.env.DB_URL }\n"
                "app.listen(3000)\n"
            ),
            "client/api.ts": (
                "import axios from 'axios'\n"
                "const http = axios.create({})\n"
                "export const load = (id: string) => http.get(`/api/items/${id}`)\n"
            ),
        }
    )
    assert graph.routes["route:GET /api/items/{id}"].handler == "sym:server/app.js#list"
    post = graph.routes["route:POST /api/items"].handler
    assert post == "sym:server/app.js#POST /api/items"
    assert (post, "sym:server/app.js#save") in edges(graph, "calls")
    assert ("sym:server/app.js#save", "env:DB_URL") in edges(graph, "reads_env")
    assert ("sym:client/api.ts#load", "route:GET /api/items/{id}") in edges(graph, "http_request")
    assert ("server/app.js", "server") in {(p, k) for p, k, *_ in graph.entry_points}


def test_next_route_handlers_and_wrapper_requests() -> None:
    graph = analyze(
        {
            "app/api/farmers/[id]/route.ts": "export async function GET(req: Request) { return Response.json({}) }\n",
            "lib/api.ts": (
                "async function request<T>(path: string, init?: RequestInit) { return fetch(`${BASE}${path}`, init) }\n"
                "export const api = { farmer: (id: string) => request(`/api/farmers/${id}`) }\n"
            ),
        }
    )
    assert graph.routes["route:GET /api/farmers/{id}"].handler == "sym:app/api/farmers/[id]/route.ts#GET"
    assert any(e.kind == "http_request" and e.target == "route:GET /api/farmers/{id}" for e in graph.edges)


def test_ts_nested_functions_belong_to_their_component() -> None:
    facts = ts_facts(
        "Form.tsx",
        "export function Form() {\n  const submit = async () => { await save() }\n  return <button onClick={submit} />\n}\n"
        "function save() {}\n",
    )
    nested = next(s for s in facts.symbols if s.qualname == "Form.submit")
    assert (nested.parent, nested.exported) == ("Form", False)
    graph = build_graph({"Form.tsx": facts})
    assert ("sym:Form.tsx#Form.submit", "sym:Form.tsx#save") in edges(graph, "calls")
    assert ("sym:Form.tsx#Form", "sym:Form.tsx#Form.submit") in edges(graph, "contains")


def test_external_services_and_hosts() -> None:
    graph = analyze(
        {
            "notify.py": "import httpx\nfrom openai import OpenAI\ndef send():\n    OpenAI()\n    httpx.get('https://api.example.com/x')\n",
            "web.ts": "export const ping = () => fetch('https://status.example.org/ping')\n",
        }
    )
    external = edges(graph, "external_call")
    assert ("sym:notify.py#send", "ext:openai") in external
    assert ("sym:notify.py#send", "ext:httpx") in external
    assert ("sym:web.ts#ping", "ext:status.example.org") in external
    assert graph.unmatched_requests == []  # requests to other hosts are integrations, not gaps


def test_facts_round_trip_through_json() -> None:
    facts = python_facts("backend/app/api/farmers.py", (FIXTURE / "backend/app/api/farmers.py").read_text())
    assert FileFacts.from_json(facts.to_json()) == facts


def test_test_paths() -> None:
    assert (
        is_test_path("backend/tests/test_api.py")
        and is_test_path("src/a.test.tsx")
        and is_test_path("pkg/x_test.py")
    )
    assert not is_test_path("src/testing_utils.py") and not is_test_path("src/latest.ts")


def test_tsconfig_aliases_tolerate_comments_and_trailing_commas() -> None:
    aliases = tsconfig_aliases(
        {
            "frontend/tsconfig.json": '{\n // c\n "compilerOptions": {"baseUrl": ".", "paths": {"@/*": ["./*"],},},}'
        }
    )
    assert aliases == [("@/", "frontend/")]


def test_packages_resolve_without_init_files() -> None:
    """Empty __init__.py files are not indexed, and namespace packages have none."""
    graph = analyze(
        {
            "svc/app/main.py": "from app.api import orders\napp = FastAPI()\napp.include_router(orders.router, prefix='/api')\n",
            "svc/app/api/orders.py": "router = APIRouter()\n@router.get('/orders')\ndef list_orders():\n    return []\n",
        }
    )
    assert "route:GET /api/orders" in graph.routes
    assert ("file:svc/app/main.py", "file:svc/app/api/orders.py") in edges(graph, "imports")
    assert not any(p.endswith("__init__.py") for p in graph.files)


def test_inherited_methods_and_super_calls_resolve_through_base_classes() -> None:
    graph = analyze(
        {
            "pkg/base.py": "class Serializer:\n    def load_payload(self, p):\n        return p\n",
            "pkg/timed.py": "from pkg.base import Serializer\n"
            "class Timed(Serializer):\n    def loads(self, s):\n        return self.load_payload(s)\n",
            "pkg/url.py": "from pkg.base import Serializer\n"
            "class Url(Serializer[str]):\n    def load_payload(self, p):\n        return super().load_payload(p)\n",
            "web/shapes.ts": "class Shape { area() { return 0 } }\n"
            "export class Square extends Shape { area() { return super.area() } describe() { return this.area() } }\n",
        }
    )
    calls = edges(graph, "calls")
    assert ("sym:pkg/timed.py#Timed.loads", "sym:pkg/base.py#Serializer.load_payload") in calls
    assert ("sym:pkg/url.py#Url.load_payload", "sym:pkg/base.py#Serializer.load_payload") in calls
    assert ("sym:web/shapes.ts#Square.area", "sym:web/shapes.ts#Shape.area") in calls
    # this.area() in Square is Square's own override, not the base method.
    assert ("sym:web/shapes.ts#Square.describe", "sym:web/shapes.ts#Square.area") in calls
    assert ("sym:web/shapes.ts#Square.describe", "sym:web/shapes.ts#Shape.area") not in calls


def test_functions_in_a_named_object_literal_are_methods_of_it() -> None:
    graph = analyze(
        {
            "lib/api.ts": "async function request(p: string) { return fetch(p) }\n"
            "export const api = {\n  graph: (id: string) => request(`/g/${id}`),\n  meta() { return request('/m') },\n"
            "} satisfies Record<string, unknown>\n"
            "export const settings = { retries: 3 }\n",
            "ui/Page.tsx": "import { api } from '../lib/api'\nexport function Page() { api.meta(); return null }\n",
        }
    )
    assert {"sym:lib/api.ts#api", "sym:lib/api.ts#api.graph", "sym:lib/api.ts#api.meta"} <= set(graph.symbols)
    assert "sym:lib/api.ts#settings" not in graph.symbols  # data, not a namespace of functions
    calls = edges(graph, "calls")
    assert ("sym:ui/Page.tsx#Page", "sym:lib/api.ts#api.meta") in calls
    assert ("sym:lib/api.ts#api.graph", "sym:lib/api.ts#request") in calls
    assert ("sym:ui/Page.tsx#Page", "sym:lib/api.ts#api.graph") not in calls


def test_requests_from_any_test_client_name_in_test_files_reach_the_route() -> None:
    graph = analyze(
        {
            "api/main.py": "app = FastAPI()\n@app.post('/logout')\ndef logout():\n    return None\n",
            "tests/test_auth.py": "def test_logout(browser):\n    browser.post('/logout')\n",
            # Outside tests a dict-like .get("/x") is not taken for a request.
            "api/cache.py": "def lookup(store):\n    return store.get('/logout')\n",
        }
    )
    requests = {(e.source, e.target) for e in graph.edges if e.kind == "http_request"}
    assert requests == {("sym:tests/test_auth.py#test_logout", "route:POST /logout")}


def test_imports_resolve_under_the_importers_source_root_not_a_nested_fixture() -> None:
    graph = analyze(
        {
            "backend/app/main.py": "def create_app():\n    return 1\napp = create_app()\n",
            "backend/tests/conftest.py": "from app.main import app\n",
            # A fixture project inside the tests, with its own `app` package.
            "backend/tests/fixtures/shop/backend/app/main.py": "app = 2\n",
            "backend/tests/fixtures/shop/backend/tests/test_shop.py": "from app.main import app\n",
        }
    )
    imports = {(e.source, e.target) for e in graph.edges if e.kind == "imports"}
    assert ("file:backend/tests/conftest.py", "file:backend/app/main.py") in imports
    fixture = "backend/tests/fixtures/shop/backend"
    assert (f"file:{fixture}/tests/test_shop.py", f"file:{fixture}/app/main.py") in imports
