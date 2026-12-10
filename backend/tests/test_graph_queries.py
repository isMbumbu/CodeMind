"""Change impact, flow traces and assessments, checked against the hand-written farmshop answer key."""

import json

import pytest

from app.analysis.graph import CodeGraph
from app.analysis.queries import (
    GraphIndex,
    assess,
    find_nodes,
    impact,
    import_cycles,
    possibly_unused,
    trace,
    untested_with_callers,
)
from app.analysis.serialize import graph_from_json, graph_to_json
from tests.test_analysis import EXPECTED, FIXTURE, analyze, fixture_paths


@pytest.fixture(scope="module")
def graph() -> CodeGraph:
    built = analyze({p.relative_to(FIXTURE).as_posix(): p.read_text() for p in fixture_paths()})
    # Every query runs on a graph that went through storage, as it does in the app.
    return graph_from_json(graph_to_json(built))


@pytest.fixture(scope="module")
def index(graph: CodeGraph) -> GraphIndex:
    return GraphIndex(graph)


def test_graph_survives_storage_unchanged(graph: CodeGraph) -> None:
    assert graph_to_json(graph_from_json(graph_to_json(graph))) == graph_to_json(graph)


def test_impact_matches_the_answer_key(index: GraphIndex) -> None:
    key = EXPECTED["impact"]
    result = impact(index, key["target"])
    assert [n.key for n in result.dependents if n.depth == 1] == key["direct"]
    assert [n.key for n in result.dependents if n.depth > 1] == key["indirect"]
    assert [n.key for n in result.routes] == key["routes"]
    assert [n.key for n in result.frontend_callers] == key["frontend_callers"]
    assert sorted({f"file:{t.test_file}" for t in result.tests}) == key["tests"]


def test_impact_cites_evidence_and_weakest_confidence(index: GraphIndex) -> None:
    result = impact(index, EXPECTED["impact"]["target"])
    direct = result.dependents[0]
    assert direct.evidence.path == "backend/app/services/registration.py" and direct.evidence.line > 0
    assert direct.confidence == "confirmed"
    # A frontend request is matched to the route by URL: everything through it is an inference.
    assert all(c.confidence == "inferred" for c in result.frontend_callers)
    assert [t.direct for t in result.tests] == [True, False]  # test_phone first: it calls the target


def test_impact_of_a_file_covers_its_definitions(index: GraphIndex) -> None:
    result = impact(index, "file:backend/app/utils/phone.py")
    assert "sym:backend/app/utils/phone.py#normalize_phone" in result.seeds
    assert "sym:backend/app/services/registration.py#register" in {n.key for n in result.dependents}
    # Test files are never listed as dependents: they appear as tests.
    assert all("tests/" not in n.key for n in result.dependents)


def test_impact_lists_side_effects_of_the_target(index: GraphIndex) -> None:
    result = impact(index, "sym:backend/app/integrations/sms.py#send_welcome_sms")
    assert {e.target for e in result.side_effects} >= {"env:SMS_API_KEY", "ext:httpx"}


def test_untested_dependents_are_direct_callers_no_test_reaches(index: GraphIndex) -> None:
    result = impact(index, "sym:backend/app/services/discounts.py#discount_for")
    assert "sym:backend/app/services/pricing.py#quote" in result.untested_dependents


def test_cycles_unused_and_untested_match_the_answer_key(graph: CodeGraph, index: GraphIndex) -> None:
    assert import_cycles(graph) == EXPECTED["cycles"]
    assert possibly_unused(index) == EXPECTED["unused"]
    assert untested_with_callers(index) == EXPECTED["untested_with_callers"]


def test_assessment_labels_guesses_as_inferences(index: GraphIndex) -> None:
    findings = assess(index)
    kinds = {f.kind for f in findings}
    assert {"cycle", "unused", "untested", "unmatched_request"} <= kinds
    assert all(f.confidence == "inferred" for f in findings if f.kind in ("unused", "unmatched_request"))
    unmatched = next(f for f in findings if f.kind == "unmatched_request")
    assert "DELETE" in unmatched.message and unmatched.line


def test_trace_follows_a_form_to_the_database_and_out(index: GraphIndex) -> None:
    root, truncated = trace(index, "sym:frontend/src/components/RegisterForm.tsx#RegisterForm")
    seen: set[str] = set()

    def walk(node) -> None:  # type: ignore[no-untyped-def]
        seen.add(node.key)
        for child in node.children:
            walk(child)

    walk(root)
    # form → submit handler → API client → route → handler → service → repository → model,
    # plus the SMS integration's env var and HTTP client.
    assert {
        "sym:frontend/src/api/farmers.ts#registerFarmer",
        "route:POST /api/farmers",
        "sym:backend/app/api/farmers.py#register_farmer",
        "sym:backend/app/services/registration.py#register",
        "sym:backend/app/db/models.py#Farmer",
    } <= seen
    assert not truncated


def test_trace_marks_inferred_steps(index: GraphIndex) -> None:
    root, _ = trace(index, "sym:frontend/src/api/farmers.ts#registerFarmer")
    route = next(c for c in root.children if c.key.startswith("route:"))
    assert route.confidence == "inferred" and route.evidence and route.evidence.kind == "http_request"
    assert all(c.confidence == "inferred" for c in route.children)


def test_find_nodes_ranks_exact_names_first(index: GraphIndex) -> None:
    assert find_nodes(index, "register")[0] == "sym:backend/app/services/registration.py#register"
    assert "file:backend/app/utils/phone.py" in find_nodes(index, "phone.py")
    assert find_nodes(index, "  ") == []


def test_find_nodes_finds_api_routes_by_method_and_path(index: GraphIndex) -> None:
    assert find_nodes(index, "POST /api/farmers")[0] == "route:POST /api/farmers"
    assert find_nodes(index, "/api/farmers")[0] == "route:POST /api/farmers"
    assert "route:POST /api/farmers" in find_nodes(index, "/api/farm")


def test_answer_key_is_valid_json() -> None:
    assert json.loads((FIXTURE.parent / "farmshop_expected.json").read_text())["impact"]


def test_api_tests_reach_handlers_through_the_test_client() -> None:
    graph = analyze(
        {
            "app/main.py": "app = FastAPI()\n@app.get('/items/{item_id}')\ndef read_item(item_id):\n    return load(item_id)\n"
            "def load(item_id):\n    return {}\n",
            "app/jobs.py": "from app.main import load\ndef nightly():\n    load(1)\n",
            "tests/test_api.py": "def test_read(client):\n    assert client.get(f'/items/{42}').status_code == 200\n"
            "def test_missing(client):\n    client.get('/nope')\n",
        }
    )
    index = GraphIndex(graph)
    # load() is called by nightly(), and reached by a test through GET /items/{item_id}.
    assert untested_with_callers(index) == []
    result = impact(index, "sym:app/main.py#load")
    assert [(t.test_file, t.covers, t.confidence) for t in result.tests] == [
        ("tests/test_api.py", "route:GET /items/{item_id}", "inferred")
    ]
    assert result.frontend_callers == []  # a test's request is a test, not a caller
    assert graph.unmatched_requests == []  # tests request missing routes on purpose


def test_framework_registered_and_tooling_code_is_not_called_unused() -> None:
    graph = analyze(
        {
            "app/worker.py": "@signals.worker_ready.connect\ndef on_ready(**kw):\n    pass\ndef orphan():\n    pass\n",
            "migrations/versions/0001_init.py": "def upgrade():\n    pass\ndef downgrade():\n    pass\n",
            "web/vitest.setup.ts": "export function install() {}\n",
        }
    )
    assert possibly_unused(GraphIndex(graph)) == ["sym:app/worker.py#orphan"]


def test_nested_definitions_are_reached_through_their_parent() -> None:
    graph = analyze(
        {
            "web/useThing.ts": "export function useThing() {\n  const update = () => helper()\n  update()\n}\nexport function helper() {}\n",
            "web/other.ts": "import { helper } from './useThing'\nexport function other() { helper() }\n",
            "web/useThing.test.ts": "import { useThing } from './useThing'\ntest('x', () => useThing())\n",
        }
    )
    assert untested_with_callers(GraphIndex(graph)) == []


def test_code_run_when_a_test_imports_a_module_is_reached() -> None:
    graph = analyze(
        {
            "app/main.py": "def create_app():\n    return configure()\ndef configure():\n    return 1\napp = create_app()\n",
            "app/cli.py": "from app.main import create_app\ndef run():\n    create_app()\n",
            "tests/conftest.py": "from app.main import app\n",
        }
    )
    assert untested_with_callers(GraphIndex(graph)) == []


def test_a_route_as_target_lists_its_callers_and_the_tests_that_request_it() -> None:
    graph = analyze(
        {
            "api/main.py": "app = FastAPI()\n@app.get('/items')\ndef items():\n    return []\n",
            "web/client.ts": "export function load() { return fetch('/items') }\n",
            # Two requests from one test file are one covering test.
            "tests/test_items.py": "def test_items(client):\n    client.get('/items')\n    client.get('/items')\n",
        }
    )
    result = impact(GraphIndex(graph), "route:GET /items")
    assert [r.key for r in result.routes] == ["route:GET /items"]
    assert [c.key for c in result.frontend_callers] == ["sym:web/client.ts#load"]
    assert [t.test_file for t in result.tests] == ["tests/test_items.py"]
