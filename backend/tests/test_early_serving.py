"""A snapshot is served before its vectors exist, answering with keyword search until then."""

import uuid
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import JobStatus, Repository, RepositoryStatus, Snapshot
from app.ingestion.pipeline import IndexingDeps, run_index_job
from app.retrieval.search import PROVIDER_DOWN_NOTE, VECTORS_PENDING_NOTE
from tests.fakes import FIXTURE_SHA, FakeEmbedder, RecordingDispatcher
from tests.test_api import REPO_URL
from tests.test_pipeline import load, new_job
from tests.test_snapshots import SECOND_SHA, index, new_commit


class ObservingEmbedder(FakeEmbedder):
    """Records what a request would see while a document batch is being embedded."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        super().__init__()
        self.session_factory = session_factory
        self.seen: list[tuple[uuid.UUID | None, bool | None]] = []

    def embed(self, texts: list[str], *, purpose: Any = "document") -> list[list[float]]:
        if purpose == "document":
            with self.session_factory() as db:
                repo = db.query(Repository).one()
                snap = db.get(Snapshot, repo.active_snapshot_id) if repo.active_snapshot_id else None
                self.seen.append((repo.active_snapshot_id, snap.semantic_ready if snap else None))
        return super().embed(texts, purpose=purpose)


def test_first_index_is_served_while_it_embeds(
    deps: IndexingDeps, session_factory: sessionmaker[Session]
) -> None:
    deps.embedder = observer = ObservingEmbedder(session_factory)
    job, repo = index(deps, session_factory)
    assert observer.seen, "nothing was embedded"
    # Every embedding batch ran while the new snapshot was already served, keyword-only.
    assert {seen for seen in observer.seen} == {(job.snapshot_id, False)}
    with session_factory() as db:
        snap = db.get(Snapshot, repo.active_snapshot_id)
        assert snap is not None and snap.semantic_ready and snap.embedded_at is not None


def test_reindex_keeps_serving_the_embedded_snapshot_until_done(
    deps: IndexingDeps, session_factory: sessionmaker[Session]
) -> None:
    _, first = index(deps, session_factory)
    new_commit(deps, SECOND_SHA)
    (deps.fetcher.root / "src" / "app" / "new.py").write_text("def brand_new():\n    return 1\n")  # type: ignore[attr-defined]
    deps.embedder = observer = ObservingEmbedder(session_factory)
    job, second = index(deps, session_factory)
    assert observer.seen and set(observer.seen) == {(first.active_snapshot_id, True)}
    assert second.active_snapshot_id == job.snapshot_id != first.active_snapshot_id


def test_failed_embedding_leaves_a_keyword_searchable_index_that_reindex_completes(
    deps: IndexingDeps, session_factory: sessionmaker[Session]
) -> None:
    deps.embedder.fail = True  # type: ignore[attr-defined]
    job_id = new_job(session_factory)
    run_index_job(job_id, deps)
    job, repo = load(session_factory, job_id)
    assert job.status == JobStatus.FAILED and repo.status == RepositoryStatus.READY
    with session_factory() as db:
        partial = db.get(Snapshot, repo.active_snapshot_id)
        assert partial is not None and not partial.semantic_ready and partial.file_count == repo.file_count

    # Same commit, same settings: not "already up to date", because the vectors are missing.
    deps.embedder.fail = False  # type: ignore[attr-defined]
    job, repo = index(deps, session_factory)
    assert job.chunks_embedded == job.chunks_total > 0
    with session_factory() as db:
        snap = db.get(Snapshot, repo.active_snapshot_id)
        assert snap is not None and snap.semantic_ready
    assert deps.store.count(repo.id, repo.active_snapshot_id) == repo.chunk_count


def test_chat_uses_keyword_search_before_vectors_exist(
    client: TestClient, embedder: FakeEmbedder, chat_model: Any
) -> None:
    embedder.fail = True  # the provider is down for the whole first index
    repo_id = client.post("/api/repositories", json={"url": REPO_URL}).json()["repository"]["id"]
    repo = client.get(f"/api/repositories/{repo_id}").json()
    assert repo["search_mode"] == "keyword" and repo["latest_job"]["status"] == "failed"
    assert len(client.get(f"/api/repositories/{repo_id}/files").json()) == repo["file_count"] > 0

    body = client.post(
        "/api/chat", json={"repository_id": repo_id, "question": "How is the password hash checked?"}
    ).json()
    assert body["retrieval"] == "keyword" and body["retrieval_note"] == VECTORS_PENDING_NOTE
    assert body["commit_sha"] == FIXTURE_SHA
    top = body["citations"][0]
    assert top["path"] == "src/app/auth.py" and top["score"] is None
    assert {"password", "hash"} <= set(top["matched_terms"])
    assert "src/app/auth.py" in chat_model.calls[-1][1]["content"]  # the model saw the excerpt


def test_chat_falls_back_to_keyword_search_when_the_query_cannot_be_embedded(
    client: TestClient, embedder: FakeEmbedder, dispatcher: RecordingDispatcher
) -> None:
    repo_id = client.post("/api/repositories", json={"url": REPO_URL}).json()["repository"]["id"]
    assert client.get(f"/api/repositories/{repo_id}").json()["search_mode"] == "semantic"
    embedder.fail = True
    body = client.post(
        "/api/chat", json={"repository_id": repo_id, "question": "where is invoiceTotal computed"}
    ).json()
    assert body["retrieval"] == "keyword" and body["retrieval_note"] == PROVIDER_DOWN_NOTE
    # The definition and its call site both mention the identifier; both are found.
    assert {"src/web/billing.ts", "src/web/routes.ts"} <= {c["path"] for c in body["citations"]}


def test_hybrid_answers_carry_similarity_scores_and_matched_terms(client: TestClient) -> None:
    repo_id = client.post("/api/repositories", json={"url": REPO_URL}).json()["repository"]["id"]
    body = client.post(
        "/api/chat", json={"repository_id": repo_id, "question": "authenticate username password"}
    ).json()
    assert body["retrieval"] == "hybrid" and body["retrieval_note"] is None
    # Each excerpt shows how it was found: a similarity score (vectors), matched words (keywords), or both.
    assert body["citations"]
    assert all(isinstance(c["score"], float) or c["matched_terms"] for c in body["citations"])
    assert any(c["matched_terms"] for c in body["citations"])
