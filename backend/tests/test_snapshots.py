"""Commit snapshots and incremental re-indexing.

The served snapshot is never modified by a job; unchanged files reuse chunks and vectors.
"""

import uuid
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import Chunk, IndexJob, JobStatus, Repository, RepositoryStatus, Snapshot, SourceFile
from app.ingestion.pipeline import IndexingDeps, run_index_job, tag_legacy_vectors
from app.retrieval.search import semantic_search
from app.vectorstore.qdrant_store import VectorPoint
from tests.fakes import FakeEmbedder, LocalFetcher
from tests.test_pipeline import load, new_job

SECOND_SHA = "1" * 40
THIRD_SHA = "2" * 40


def index(deps: IndexingDeps, session_factory: sessionmaker[Session]) -> tuple[IndexJob, Repository]:
    job_id = new_job(session_factory)
    run_index_job(job_id, deps)
    job, repo = load(session_factory, job_id)
    assert job.status == JobStatus.SUCCEEDED, job.error
    return job, repo


def embedded_texts(embedder: FakeEmbedder, since: int = 0) -> list[str]:
    return [text for call in embedder.calls[since:] for text in call]


def snapshot_count(session_factory: sessionmaker[Session]) -> int:
    with session_factory() as db:
        return db.scalar(select(func.count()).select_from(Snapshot)) or 0


def new_commit(deps: IndexingDeps, sha: str) -> LocalFetcher:
    fetcher = deps.fetcher
    assert isinstance(fetcher, LocalFetcher)
    fetcher.commit_sha = sha
    return fetcher


def test_first_index_creates_the_active_snapshot(
    deps: IndexingDeps, session_factory: sessionmaker[Session]
) -> None:
    job, repo = index(deps, session_factory)
    assert repo.active_snapshot_id is not None and job.snapshot_id == repo.active_snapshot_id
    assert job.files_reused == job.chunks_reused == 0
    with session_factory() as db:
        snap = db.get(Snapshot, repo.active_snapshot_id)
        assert snap is not None and snap.status == "ready" and snap.commit_sha == repo.commit_sha
        assert snap.file_count == repo.file_count and snap.chunk_count == repo.chunk_count
    assert deps.store.count(repo.id, repo.active_snapshot_id) == repo.chunk_count


def test_reindexing_the_same_commit_embeds_nothing(
    deps: IndexingDeps, session_factory: sessionmaker[Session]
) -> None:
    _, first = index(deps, session_factory)
    calls = len(deps.embedder.calls)  # type: ignore[attr-defined]

    job, repo = index(deps, session_factory)
    assert len(deps.embedder.calls) == calls  # type: ignore[attr-defined]
    assert repo.active_snapshot_id == first.active_snapshot_id == job.snapshot_id
    assert job.files_reused == job.files_indexed == repo.file_count
    assert job.chunks_reused == job.chunks_total == repo.chunk_count
    assert snapshot_count(session_factory) == 1


def test_new_commit_embeds_only_changed_and_added_files(
    deps: IndexingDeps, session_factory: sessionmaker[Session], fixture_repo: Path
) -> None:
    _, first = index(deps, session_factory)
    before = len(deps.embedder.calls)  # type: ignore[attr-defined]

    auth = fixture_repo / "src/app/auth.py"
    auth.write_text(
        auth.read_text() + "\n\ndef logout(session_id: str) -> None:\n    SESSIONS.pop(session_id)\n"
    )
    (fixture_repo / "src/app/audit.py").write_text("def record(event: str) -> None:\n    print(event)\n")
    (fixture_repo / "src/web/billing.ts").unlink()
    new_commit(deps, SECOND_SHA)

    job, repo = index(deps, session_factory)
    texts = embedded_texts(deps.embedder, before)  # type: ignore[arg-type]
    assert texts, "changed files must be embedded"
    assert {t.split(" (")[0] for t in texts} == {"File: src/app/auth.py", "File: src/app/audit.py"}
    assert job.files_indexed == 5 and job.files_reused == 3  # db.py, routes.ts, README.md
    assert job.chunks_reused == job.chunks_total - len(texts)
    assert repo.commit_sha == SECOND_SHA and repo.active_snapshot_id != first.active_snapshot_id

    # Every chunk of the new snapshot has a vector, and search sees only the new snapshot.
    assert deps.store.count(repo.id, repo.active_snapshot_id) == repo.chunk_count
    with session_factory() as db:
        paths = set(
            db.scalars(select(SourceFile.path).where(SourceFile.snapshot_id == repo.active_snapshot_id))
        )
        assert "src/web/billing.ts" not in paths and "src/app/audit.py" in paths
        hits = semantic_search(
            db,
            store=deps.store,
            embedder=deps.embedder,
            repository_id=repo.id,
            snapshot_id=repo.active_snapshot_id,  # type: ignore[arg-type]
            query="logout session",
            top_k=8,
            min_score=0.0,
        )
        ids = {h.chunk_id for h in hits}
        owners = set(db.scalars(select(Chunk.snapshot_id).where(Chunk.id.in_(ids))))
    assert hits and owners == {repo.active_snapshot_id}
    assert hits[0].path == "src/app/auth.py"
    assert "billing.ts" not in {h.path for h in hits}


def test_changed_index_settings_reembed_everything(
    deps: IndexingDeps, session_factory: sessionmaker[Session]
) -> None:
    index(deps, session_factory)
    before = len(deps.embedder.calls)  # type: ignore[attr-defined]
    deps.settings = deps.settings.model_copy(update={"chunk_lines": 40, "chunk_overlap": 5})

    job, repo = index(deps, session_factory)  # same commit, different chunking
    assert job.files_reused == job.chunks_reused == 0
    assert len(embedded_texts(deps.embedder, before)) == repo.chunk_count  # type: ignore[arg-type]


def test_failed_reindex_keeps_serving_the_previous_snapshot(
    deps: IndexingDeps, session_factory: sessionmaker[Session], fixture_repo: Path
) -> None:
    _, first = index(deps, session_factory)
    (fixture_repo / "src/app/audit.py").write_text("def record(event: str) -> None:\n    print(event)\n")
    new_commit(deps, SECOND_SHA)
    deps.embedder.fail = True  # type: ignore[attr-defined]  # fails after unchanged vectors were copied

    job_id = new_job(session_factory)
    run_index_job(job_id, deps)
    job, repo = load(session_factory, job_id)
    assert job.status == JobStatus.FAILED and job.snapshot_id is None
    assert repo.status == RepositoryStatus.READY
    assert repo.active_snapshot_id == first.active_snapshot_id and repo.commit_sha == first.commit_sha
    assert snapshot_count(session_factory) == 1  # the half-built snapshot is gone...
    assert deps.store.count(repo.id) == first.chunk_count  # ...and so are its copied vectors


def test_old_snapshots_are_pruned_with_their_vectors(
    deps: IndexingDeps, session_factory: sessionmaker[Session], fixture_repo: Path
) -> None:
    deps.settings = deps.settings.model_copy(update={"snapshots_retained": 2})
    _, first = index(deps, session_factory)
    for n, sha in enumerate((SECOND_SHA, THIRD_SHA)):
        (fixture_repo / f"src/app/extra{n}.py").write_text(f"def extra{n}() -> int:\n    return {n}\n")
        new_commit(deps, sha)
        _, repo = index(deps, session_factory)

    with session_factory() as db:
        kept = db.scalars(select(Snapshot).where(Snapshot.repository_id == repo.id)).all()
        assert {s.commit_sha for s in kept} == {SECOND_SHA, THIRD_SHA}
        assert (
            db.scalar(
                select(func.count()).select_from(Chunk).where(Chunk.snapshot_id == first.active_snapshot_id)
            )
            == 0
        )
    assert deps.store.count(repo.id, first.active_snapshot_id) == 0
    assert deps.store.count(repo.id) == sum(s.chunk_count for s in kept)


def test_missing_vectors_are_embedded_again(
    deps: IndexingDeps, session_factory: sessionmaker[Session], fixture_repo: Path
) -> None:
    _, first = index(deps, session_factory)
    deps.store.delete_snapshot(first.id, first.active_snapshot_id)  # type: ignore[arg-type]  # e.g. a lost volume
    (fixture_repo / "src/app/audit.py").write_text("def record(event: str) -> None:\n    print(event)\n")
    new_commit(deps, SECOND_SHA)

    job, repo = index(deps, session_factory)
    assert job.chunks_reused == 0
    assert job.chunks_embedded == repo.chunk_count == deps.store.count(repo.id, repo.active_snapshot_id)


def test_vectors_from_before_snapshots_are_tagged_and_searchable(
    deps: IndexingDeps, session_factory: sessionmaker[Session]
) -> None:
    _, repo = index(deps, session_factory)
    assert repo.active_snapshot_id is not None
    with session_factory() as db:
        chunk = db.scalars(select(Chunk).where(Chunk.path == "src/app/auth.py")).first()
        assert chunk is not None
    # Rewrite one point the way the pre-snapshot pipeline stored it: no snapshot_id.
    [vector] = deps.embedder.embed(["legacy"])
    deps.store.upsert(
        [
            VectorPoint(
                id=chunk.id, vector=vector, payload={"repository_id": str(repo.id), "chunk_id": str(chunk.id)}
            )
        ]
    )
    assert deps.store.count(repo.id, repo.active_snapshot_id) == repo.chunk_count - 1

    tag_legacy_vectors(session_factory, deps.store)
    assert deps.store.count(repo.id, repo.active_snapshot_id) == repo.chunk_count


def test_snapshots_are_isolated_between_repositories(
    deps: IndexingDeps, session_factory: sessionmaker[Session]
) -> None:
    _, repo = index(deps, session_factory)
    with session_factory() as db:
        other = Repository(full_name="acme/other", name="other", source_url="https://github.com/acme/other")
        db.add(other)
        db.flush()
        job = IndexJob(repository_id=other.id)
        db.add(job)
        db.commit()
        other_job = job.id
    run_index_job(other_job, deps)
    _, other_repo = load(session_factory, other_job)
    # Same content, but nothing is shared across repositories: each has its own snapshot.
    assert other_repo.active_snapshot_id not in (None, repo.active_snapshot_id)
    [vector] = deps.embedder.embed(["authenticate password"], purpose="query")
    hits = deps.store.search(repo.id, other_repo.active_snapshot_id, vector, limit=5)  # type: ignore[arg-type]
    assert hits == []
    assert uuid.UUID(int=0) not in (repo.id, other_repo.id)
