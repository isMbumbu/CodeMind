"""The code-intelligence API, end to end: index the farmshop fixture through the real pipeline,
then ask for its graph, impact and traces."""

import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.analysis.facts import ANALYZER_VERSION
from app.analysis.service import clear_cache
from app.db.models import SnapshotGraph, SourceFile
from tests.fakes import LocalFetcher
from tests.test_analysis import EXPECTED, FIXTURE
from tests.test_api import index


@pytest.fixture
def fixture_repo(tmp_path: Path) -> Path:
    """Overrides the default fixture: this module indexes farmshop."""
    root = tmp_path / "farmshop"
    shutil.copytree(FIXTURE, root, ignore=shutil.ignore_patterns("__pycache__"))
    clear_cache()
    return root


def repo_id(client: TestClient) -> str:
    return index(client)["repository"]["id"]  # type: ignore[no-any-return]


def test_indexing_stores_facts_and_the_graph(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    repo_id(client)
    with session_factory() as db:
        graph = db.scalars(select(SnapshotGraph)).one()
        assert graph.analyzer_version == ANALYZER_VERSION and graph.symbol_count > 20
        analysed = db.scalars(select(SourceFile).where(SourceFile.facts.is_not(None))).all()
        assert {f.path for f in analysed} >= {"backend/app/utils/phone.py", "frontend/src/App.tsx"}
        assert all(f.facts_version == ANALYZER_VERSION for f in analysed)


def test_summary_lists_routes_findings_and_boundaries(client: TestClient) -> None:
    body = client.get(f"/api/repositories/{repo_id(client)}/graph").json()
    assert body["files_analyzed"] < body["files_total"]  # README, package.json... are not analysed
    routes = {r["key"]: r for r in body["routes"]}
    assert {f"route:{r}" for r in EXPECTED["routes"]} <= set(routes)
    assert routes["route:POST /api/farmers"]["callers"] == 1
    assert routes["route:POST /api/farmers"]["handler"]["name"] == "register_farmer"
    kinds = {f["kind"] for f in body["findings"]}
    assert {"cycle", "untested", "unused", "unmatched_request"} <= kinds
    assert "SMS_API_KEY" in body["env_vars"] and "httpx" in body["external_services"]
    assert body["edges"]["calls"] > 0 and body["inferred_edges"] > 0
    assert ["backend/app/services/pricing.py", "backend/app/services/discounts.py"] in body["imports"]
    assert not any("tests/" in a or "tests/" in b for a, b in body["imports"])
    # Definitions by kind add up to the total, largest first.
    kinds_counted = body["symbol_kinds"]
    assert sum(kinds_counted.values()) == body["symbols"]
    assert {"function", "class"} <= set(kinds_counted)
    assert list(kinds_counted.values()) == sorted(kinds_counted.values(), reverse=True)


def test_impact_endpoint_matches_the_answer_key(client: TestClient) -> None:
    key = EXPECTED["impact"]
    body = client.get(f"/api/repositories/{repo_id(client)}/impact", params={"target": key["target"]}).json()
    assert body["target"]["name"] == "normalize_phone" and body["target"]["line"]
    assert [d["node"]["key"] for d in body["dependents"] if d["depth"] == 1] == key["direct"]
    assert [d["node"]["key"] for d in body["dependents"] if d["depth"] > 1] == key["indirect"]
    assert [r["node"]["key"] for r in body["routes"]] == key["routes"]
    assert [c["node"]["key"] for c in body["frontend_callers"]] == key["frontend_callers"]
    assert sorted({f"file:{t['test_file']}" for t in body["tests"]}) == key["tests"]
    first = body["dependents"][0]
    assert first["evidence"]["path"].endswith("registration.py") and first["confidence"] == "confirmed"


def test_trace_crosses_from_frontend_to_backend(client: TestClient) -> None:
    rid = repo_id(client)
    response = client.get(
        f"/api/repositories/{rid}/trace", params={"start": "sym:frontend/src/api/farmers.ts#registerFarmer"}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    route = body["root"]["children"][0]
    assert route["node"]["type"] == "route" and route["confidence"] == "inferred"
    assert route["children"][0]["node"]["name"] == "register_farmer"


def test_search_and_unknown_targets(client: TestClient) -> None:
    rid = repo_id(client)
    found = client.get(f"/api/repositories/{rid}/graph/search", params={"q": "normalize"}).json()
    assert found[0]["key"] == "sym:backend/app/utils/phone.py#normalize_phone"
    missing = client.get(f"/api/repositories/{rid}/impact", params={"target": "sym:nope.py#x"})
    assert missing.status_code == 404


def test_graph_is_rebuilt_when_missing(client: TestClient, session_factory: sessionmaker[Session]) -> None:
    """Snapshots indexed before analysis existed get a graph on first use, from stored content."""
    rid = repo_id(client)
    with session_factory() as db:
        db.query(SnapshotGraph).delete()
        for f in db.scalars(select(SourceFile)):
            f.facts = f.facts_version = None
        db.commit()
    clear_cache()
    body = client.get(f"/api/repositories/{rid}/graph").json()
    assert body["symbols"] > 20
    with session_factory() as db:
        assert db.scalars(select(SnapshotGraph)).one().analyzer_version == ANALYZER_VERSION


def test_unchanged_files_reuse_their_facts_on_reindex(
    client: TestClient,
    fixture_repo: Path,
    fetcher: LocalFetcher,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rid = repo_id(client)
    fetcher.commit_sha = "b" * 40  # a new commit: the same commit would be reported as up to date
    (fixture_repo / "backend/app/utils/phone.py").write_text(
        (fixture_repo / "backend/app/utils/phone.py").read_text() + "\n\ndef added() -> None:\n    pass\n"
    )
    parsed: list[str] = []
    import app.ingestion.pipeline as pipeline

    real = pipeline.analyze_file

    def counting(path: str, language: str, content: str):  # type: ignore[no-untyped-def]
        parsed.append(path)
        return real(path, language, content)

    monkeypatch.setattr(pipeline, "analyze_file", counting)
    assert client.post(f"/api/repositories/{rid}/reindex").status_code == 202
    assert parsed == ["backend/app/utils/phone.py"]
    names = client.get(f"/api/repositories/{rid}/graph/search", params={"q": "added"}).json()
    assert names and names[0]["name"] == "added"
