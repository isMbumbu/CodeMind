import uuid

import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.core.providers import ConfigurationError
from app.db.models import IndexJob, JobStatus, Repository, RepositoryStatus, Snapshot
from app.worker import tasks


def test_misconfigured_worker_fails_the_job_instead_of_leaving_it_queued(
    session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    with session_factory() as db:
        repo = Repository(
            full_name="acme/service", name="service", source_url="https://github.com/acme/service"
        )
        db.add(repo)
        db.flush()
        job = IndexJob(repository_id=repo.id)
        db.add(job)
        db.commit()
        job_id: uuid.UUID = job.id

    def missing_key() -> None:
        raise ConfigurationError("OPENAI_API_KEY is not configured.")

    monkeypatch.setattr(tasks, "build_deps", missing_key)
    monkeypatch.setattr(tasks, "get_session_factory", lambda: session_factory)
    tasks.execute(job_id)

    with session_factory() as db:
        stored = db.get(IndexJob, job_id)
        assert stored is not None
        assert stored.status == JobStatus.FAILED
        assert stored.error == "The indexing worker is misconfigured: OPENAI_API_KEY is not configured."
        assert stored.repository.status == RepositoryStatus.FAILED


def test_worker_start_fails_jobs_left_by_a_dead_worker(session_factory: sessionmaker[Session]) -> None:
    from app.ingestion.pipeline import INTERRUPTED_MESSAGE, recover_interrupted_jobs

    with session_factory() as db:
        repo = Repository(
            full_name="acme/service", name="service", source_url="https://github.com/acme/service"
        )
        db.add(repo)
        db.flush()
        running = IndexJob(repository_id=repo.id, status=JobStatus.EMBEDDING)
        queued = IndexJob(repository_id=repo.id, status=JobStatus.QUEUED)
        db.add_all([running, queued])
        db.commit()
        running_id, queued_id = running.id, queued.id

        building = Snapshot(repository_id=repo.id, commit_sha="f" * 40)
        db.add(building)
        db.flush()
        db.get(IndexJob, running_id).snapshot_id = building.id  # type: ignore[union-attr]
        db.commit()
        building_id = building.id

    assert recover_interrupted_jobs(session_factory) == 1

    with session_factory() as db:
        stuck = db.get(IndexJob, running_id)
        waiting = db.get(IndexJob, queued_id)
        assert stuck is not None and waiting is not None
        assert stuck.status == JobStatus.FAILED and stuck.error == INTERRUPTED_MESSAGE
        assert waiting.status == JobStatus.QUEUED  # its message is still in the broker
        assert db.get(Snapshot, building_id) is None  # the half-built snapshot is discarded
