import uuid

import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.core.providers import ConfigurationError
from app.db.models import IndexJob, JobStatus, Repository, RepositoryStatus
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
