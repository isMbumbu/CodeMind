"""Graph-aware retrieval: definitions a question names in code form are added from the code graph."""

import uuid

from fastapi.testclient import TestClient

from app.retrieval.graph_context import code_names, merge
from app.retrieval.search import RetrievedChunk
from tests.fakes import FakeChatModel
from tests.test_code_api import fixture_repo, repo_id  # noqa: F401  (indexes farmshop)


def chunk(path: str, start: int, end: int) -> RetrievedChunk:
    return RetrievedChunk(uuid.uuid4(), path, "python", start, end, "text", 0.5)


def test_only_names_written_as_code_are_picked() -> None:
    question = (
        "What calls `register` and normalize_phone()? Does RegisterForm.onSubmit use useFarmers or the chat?"
    )
    assert code_names(question) == ["register", "normalize_phone", "RegisterForm.onSubmit", "useFarmers"]
    assert code_names("How does registration work and what does chat do?") == []


def test_graph_excerpts_come_first_and_search_results_do_not_repeat_them() -> None:
    graph = [chunk("a.py", 10, 30)]
    found = [chunk("a.py", 20, 40), chunk("b.py", 1, 9), chunk("c.py", 1, 9)]
    merged = merge(graph, found, limit=3, budget=1000, count=len)
    assert [(c.path, c.start_line) for c in merged] == [("a.py", 10), ("b.py", 1), ("c.py", 1)]
    assert merge([], found, limit=8, budget=1000, count=len) == found  # no named definition: unchanged


def test_excerpts_stop_at_the_token_budget_and_graph_excerpts_leave_room_for_search() -> None:
    graph = [chunk("g.py", i * 10, i * 10 + 5) for i in range(5)]  # 4 "tokens" each (count=len)
    found = [chunk("s.py", i * 10, i * 10 + 5) for i in range(5)]
    merged = merge(graph, found, limit=20, budget=20, count=len)
    paths = [c.path for c in merged]
    assert paths.count("g.py") == 3  # 60% of 20 tokens
    assert paths.count("s.py") == 2 and len(merged) * 4 <= 20
    big = [RetrievedChunk(uuid.uuid4(), "big.py", "python", 1, 900, "x" * 5000, 0.9)]
    assert merge([], big, limit=8, budget=20, count=len) == big  # the best excerpt is always kept


def test_chat_adds_the_definition_its_callers_and_graph_facts(
    client: TestClient, chat_model: FakeChatModel
) -> None:
    rid = repo_id(client)
    response = client.post(
        "/api/chat", json={"repository_id": rid, "question": "What calls `normalize_phone`?"}
    )
    assert response.status_code == 200
    prompt = chat_model.calls[-1][-1]["content"]
    assert "Code graph facts" in prompt
    assert "`normalize_phone` (function) is defined at backend/app/utils/phone.py:4-" in prompt
    assert "register (backend/app/services/registration.py:12, calls, confirmed)" in prompt
    assert "Tests that call it: backend/tests/test_phone.py" in prompt
    # The definition and the call site are among the excerpts the answer may cite.
    assert "--- backend/app/utils/phone.py:" in prompt
    assert "--- backend/app/services/registration.py:" in prompt


def test_facts_say_when_no_test_calls_a_definition(client: TestClient, chat_model: FakeChatModel) -> None:
    rid = repo_id(client)
    client.post("/api/chat", json={"repository_id": rid, "question": "Is title_case tested?"})
    prompt = chat_model.calls[-1][-1]["content"]
    assert "`title_case` (function) is defined at backend/app/utils/formatting.py:1-" in prompt
    assert "No test calls it directly." in prompt


def test_plain_questions_get_no_graph_facts(client: TestClient, chat_model: FakeChatModel) -> None:
    rid = repo_id(client)
    client.post("/api/chat", json={"repository_id": rid, "question": "How does farmer registration work?"})
    assert "Code graph facts" not in chat_model.calls[-1][-1]["content"]
