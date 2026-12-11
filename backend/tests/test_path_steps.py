"""Call-path steps added to graph-aware chat, checked on the farmshop fixture graph."""

import pytest

from app.analysis.queries import GraphIndex
from app.analysis.serialize import graph_from_json, graph_to_json
from app.retrieval.graph_context import STEP_KINDS, path_steps
from tests.test_analysis import FIXTURE, analyze, fixture_paths


@pytest.fixture(scope="module")
def index() -> GraphIndex:
    built = analyze({p.relative_to(FIXTURE).as_posix(): p.read_text() for p in fixture_paths()})
    return GraphIndex(graph_from_json(graph_to_json(built)))


def keys(index: GraphIndex, start: str, limit: int = 3) -> list[str]:
    return [s.key for s in path_steps(index, start, limit)]


def test_a_frontend_request_leads_to_the_handler_that_serves_it(index: GraphIndex) -> None:
    # registerFarmer → (POST /api/farmers) → register_farmer → register: the route has no code.
    assert keys(index, "sym:frontend/src/api/farmers.ts#registerFarmer", 2) == [
        "sym:backend/app/api/farmers.py#register_farmer",
        "sym:backend/app/services/registration.py#register",
    ]


def test_nearest_steps_first_and_larger_definitions_first_at_the_same_distance(index: GraphIndex) -> None:
    steps = path_steps(index, "sym:backend/app/api/farmers.py#register_farmer", 5)
    assert [s.key for s in steps[:2]] == [
        "sym:backend/app/services/registration.py#register",  # 6 lines, called directly
        "sym:backend/app/utils/formatting.py#title_case",  # 2 lines, called directly
    ]
    # Then what register calls, largest first.
    assert steps[2].key == "sym:backend/app/integrations/sms.py#send_welcome_sms"


def test_steps_are_code_outside_tests_never_classes(index: GraphIndex) -> None:
    for start in index.graph.symbols:
        for step in path_steps(index, start, 10):
            path, symbol = index.graph.symbols[step.key]
            assert symbol.kind in STEP_KINDS
            assert "test" not in path


def test_a_component_is_followed_through_the_methods_it_contains(index: GraphIndex) -> None:
    steps = keys(index, "sym:frontend/src/components/RegisterForm.tsx#RegisterForm")
    assert "sym:frontend/src/api/farmers.ts#registerFarmer" in steps
    assert "sym:frontend/src/components/RegisterForm.tsx#RegisterForm.onSubmit" not in steps


def test_the_limit_is_respected_and_unknown_keys_have_no_steps(index: GraphIndex) -> None:
    assert len(keys(index, "sym:backend/app/api/farmers.py#register_farmer", 1)) == 1
    assert keys(index, "sym:nowhere.py#missing") == []
