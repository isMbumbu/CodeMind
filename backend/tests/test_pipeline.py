import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import Chunk, IndexJob, JobStatus, Repository, RepositoryStatus, SourceFile, utcnow
from app.ingestion.pipeline import IndexingDeps, run_index_job
from app.retrieval.search import semantic_search
from tests.fakes import FIXTURE_SHA, LocalFetcher


def new_job(session_factory: sessionmaker[Session]) -> uuid.UUID:
    with session_factory() as db:
        repo = db.scalars(select(Repository).where(Repository.full_name == "acme/service")).first()
        if repo is None:
            repo = Repository(
                full_name="acme/service", name="service", source_url="https://github.com/acme/service"
            )
            db.add(repo)
            db.flush()
        job = IndexJob(repository_id=repo.id)
        db.add(job)
        db.commit()
        return job.id


def load(session_factory: sessionmaker[Session], job_id: uuid.UUID) -> tuple[IndexJob, Repository]:
    with session_factory() as db:
        job = db.get(IndexJob, job_id)
        assert job is not None
        return job, job.repository


def test_indexes_fixture_repository(deps: IndexingDeps, session_factory: sessionmaker[Session]) -> None:
    job_id = new_job(session_factory)
    run_index_job(job_id, deps)

    job, repo = load(session_factory, job_id)
    assert job.status == JobStatus.SUCCEEDED, job.error
    assert repo.status == RepositoryStatus.READY
    assert repo.commit_sha == FIXTURE_SHA
    assert repo.file_count == 5
    assert job.chunks_embedded == job.chunks_total == repo.chunk_count > 5
    # Postgres and Qdrant agree.
    with session_factory() as db:
        assert db.scalar(select(func.count()).select_from(Chunk)) == repo.chunk_count
        stored = db.scalars(select(SourceFile.path)).all()
    assert deps.store.count(repo.id) == repo.chunk_count
    assert "secrets_link.txt" not in stored


def test_embedding_input_carries_file_path(
    deps: IndexingDeps, session_factory: sessionmaker[Session]
) -> None:
    run_index_job(new_job(session_factory), deps)
    embedded = [t for call in deps.embedder.calls for t in call]  # type: ignore[attr-defined]
    assert any(t.startswith("File: src/app/auth.py (python)") for t in embedded)


def test_search_finds_the_right_file(deps: IndexingDeps, session_factory: sessionmaker[Session]) -> None:
    job_id = new_job(session_factory)
    run_index_job(job_id, deps)
    _, repo = load(session_factory, job_id)
    with session_factory() as db:
        hits = semantic_search(
            db,
            store=deps.store,
            embedder=deps.embedder,
            repository_id=repo.id,
            snapshot_id=repo.active_snapshot_id,
            query="how does authenticate check the password hash",
            top_k=3,
            min_score=0.1,
        )
    assert hits[0].path == "src/app/auth.py"
    assert hits[0].start_line == 1


def test_reindex_replaces_instead_of_duplicating(
    deps: IndexingDeps, session_factory: sessionmaker[Session]
) -> None:
    first = new_job(session_factory)
    run_index_job(first, deps)
    _, repo = load(session_factory, first)
    count = repo.chunk_count

    second = new_job(session_factory)
    run_index_job(second, deps)
    job, repo = load(session_factory, second)
    assert job.status == JobStatus.SUCCEEDED
    assert repo.chunk_count == count
    assert deps.store.count(repo.id) == count
    with session_factory() as db:
        assert db.scalar(select(func.count()).select_from(Chunk)) == count


def test_clone_failure_marks_job_and_repo_failed(
    deps: IndexingDeps, session_factory: sessionmaker[Session], fixture_repo: object
) -> None:
    deps.fetcher = LocalFetcher(fixture_repo, error="Repository not found, or it is not public.")  # type: ignore[arg-type]
    job_id = new_job(session_factory)
    run_index_job(job_id, deps)
    job, repo = load(session_factory, job_id)
    assert job.status == JobStatus.FAILED
    assert job.error == "Repository not found, or it is not public."
    assert repo.status == RepositoryStatus.FAILED


def test_failure_before_replacement_keeps_previous_index_usable(
    deps: IndexingDeps, session_factory: sessionmaker[Session], fixture_repo: object
) -> None:
    run_index_job(new_job(session_factory), deps)
    deps.fetcher = LocalFetcher(fixture_repo, error="Could not reach GitHub. Try again shortly.")  # type: ignore[arg-type]
    job_id = new_job(session_factory)
    run_index_job(job_id, deps)
    job, repo = load(session_factory, job_id)
    assert job.status == JobStatus.FAILED
    assert repo.status == RepositoryStatus.READY
    assert deps.store.count(repo.id) == repo.chunk_count > 0


def test_embedding_failure_fails_the_job(deps: IndexingDeps, session_factory: sessionmaker[Session]) -> None:
    deps.embedder.fail = True  # type: ignore[attr-defined]
    job_id = new_job(session_factory)
    run_index_job(job_id, deps)
    job, repo = load(session_factory, job_id)
    assert job.status == JobStatus.FAILED
    assert job.error is not None and "RateLimitError" in job.error
    # The files and chunks were saved before embedding, so the repository stays usable with
    # keyword search (see test_early_serving.py); re-indexing finishes the vectors.
    assert repo.status == RepositoryStatus.READY and repo.active_snapshot_id is not None


def test_chunk_limit_fails_loudly(deps: IndexingDeps, session_factory: sessionmaker[Session]) -> None:
    deps.settings = deps.settings.model_copy(update={"max_chunks": 2})
    job_id = new_job(session_factory)
    run_index_job(job_id, deps)
    job, _ = load(session_factory, job_id)
    assert job.status == JobStatus.FAILED
    assert job.error is not None and "more than 2 chunks" in job.error


def test_empty_repository_fails_with_clear_message(
    deps: IndexingDeps, session_factory: sessionmaker[Session], tmp_path: object
) -> None:
    empty = tmp_path / "empty"  # type: ignore[operator]
    empty.mkdir()
    deps.fetcher = LocalFetcher(empty)
    job_id = new_job(session_factory)
    run_index_job(job_id, deps)
    job, _ = load(session_factory, job_id)
    assert job.status == JobStatus.FAILED
    assert job.error == "No indexable source files were found in the repository."


def test_finished_jobs_are_not_rerun(deps: IndexingDeps, session_factory: sessionmaker[Session]) -> None:
    job_id = new_job(session_factory)
    run_index_job(job_id, deps)
    calls = len(deps.embedder.calls)  # type: ignore[attr-defined]
    run_index_job(job_id, deps)  # e.g. a duplicate Celery delivery
    assert len(deps.embedder.calls) == calls  # type: ignore[attr-defined]


def test_interrupted_job_is_failed_not_left_running(
    deps: IndexingDeps, session_factory: sessionmaker[Session]
) -> None:
    job_id = new_job(session_factory)
    with session_factory() as db:
        job = db.get(IndexJob, job_id)
        assert job is not None
        job.status, job.started_at = JobStatus.EMBEDDING, utcnow()
        db.commit()
    run_index_job(job_id, deps)  # redelivery after a worker crash
    job, _ = load(session_factory, job_id)
    assert job.status == JobStatus.FAILED
    assert job.error == "Indexing was interrupted. Start a new index."
