"""Private code is never sent to a hosted model (app/core/privacy.py)."""

import dataclasses
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.core.privacy import is_local_url
from app.db.models import JobStatus, Repository, RepositoryStatus, Snapshot
from app.ingestion.pipeline import IndexingDeps, run_index_job
from app.main import app
from tests.fakes import FakeChatModel, FakeEmbedder
from tests.test_api import index
from tests.test_pipeline import load, new_job

LOCAL = "http://host.docker.internal:11434/v1"
HOSTED = "https://api.groq.com/openai/v1"


@pytest.mark.parametrize(
    ("url", "local"),
    [
        ("http://localhost:11434/v1", True),
        ("http://127.0.0.1:8080/v1", True),
        ("http://[::1]:11434/v1", True),
        (LOCAL, True),
        ("http://OLLAMA:11434/v1", True),
        (HOSTED, False),
        ("https://localhost.evil.example/v1", False),
        ("http://user@api.openai.com/v1", False),
        (None, False),  # the clients' default: OpenAI's hosted API
        ("", False),
    ],
)
def test_local_means_a_local_host(url: str | None, local: bool) -> None:
    assert is_local_url(url, ["localhost", "127.0.0.1", "::1", "host.docker.internal", "ollama"]) is local


def test_fallbacks_match_the_model_clients() -> None:
    base = get_settings().model_copy(
        update={"chat_base_url": None, "embedding_base_url": None, "openai_base_url": None}
    )
    assert not base.chat_is_local and not base.embeddings_are_local
    shared = base.model_copy(update={"openai_base_url": LOCAL})
    assert shared.chat_is_local and shared.embeddings_are_local
    split = shared.model_copy(update={"chat_base_url": HOSTED})
    assert not split.chat_is_local and split.embeddings_are_local


def _private_job(session_factory: sessionmaker[Session]) -> uuid.UUID:
    job_id = new_job(session_factory)
    with session_factory() as db:
        repo = db.scalars(select(Repository)).one()
        repo.private = True
        db.commit()
    return job_id


class FakeTokens:
    """Stands in for the GitHub App's installation tokens."""

    def for_repository(self, db: Session, repo: Repository) -> str | None:
        return "installation-token"


def _with_embeddings(deps: IndexingDeps, url: str) -> IndexingDeps:
    settings = deps.settings.model_copy(update={"embedding_base_url": url, "openai_base_url": None})
    return dataclasses.replace(deps, settings=settings, tokens=FakeTokens())  # type: ignore[arg-type]


def test_private_code_is_not_embedded_by_a_hosted_model(
    deps: IndexingDeps, session_factory: sessionmaker[Session], embedder: FakeEmbedder
) -> None:
    job_id = _private_job(session_factory)
    run_index_job(job_id, _with_embeddings(deps, HOSTED))

    job, repo = load(session_factory, job_id)
    assert job.status == JobStatus.SUCCEEDED, job.error
    assert repo.status == RepositoryStatus.READY
    assert embedder.purposes == []  # nothing was sent
    assert deps.store.count(repo.id) == 0
    with session_factory() as db:
        snapshot = db.get(Snapshot, repo.active_snapshot_id)
        assert snapshot is not None and not snapshot.semantic_ready  # served with keyword search
        assert repo.chunk_count > 0


def test_private_code_is_embedded_by_a_local_model(
    deps: IndexingDeps, session_factory: sessionmaker[Session], embedder: FakeEmbedder
) -> None:
    job_id = _private_job(session_factory)
    run_index_job(job_id, _with_embeddings(deps, LOCAL))

    job, repo = load(session_factory, job_id)
    assert job.status == JobStatus.SUCCEEDED, job.error
    assert set(embedder.purposes) == {"document"}
    assert deps.store.count(repo.id) == repo.chunk_count


def _make_private(session_factory: sessionmaker[Session], repo_id: str) -> None:
    with session_factory() as db:
        repo = db.get(Repository, uuid.UUID(repo_id))
        assert repo is not None
        repo.private = True
        db.commit()


def test_questions_about_private_code_are_refused_on_a_hosted_model(
    client: TestClient, session_factory: sessionmaker[Session], chat_model: FakeChatModel
) -> None:
    settings = get_settings().model_copy(update={"chat_base_url": HOSTED, "chat_api_key": "test"})
    app.dependency_overrides[get_settings] = lambda: settings
    repo_id = index(client)["repository"]["id"]
    _make_private(session_factory, repo_id)

    response = client.post("/api/chat", json={"repository_id": repo_id, "question": "How does login work?"})

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "private_hosted_model"
    assert chat_model.calls == []


def test_questions_about_private_code_are_answered_on_a_local_model(
    client: TestClient, session_factory: sessionmaker[Session], chat_model: FakeChatModel
) -> None:
    settings = get_settings().model_copy(update={"chat_base_url": LOCAL, "chat_api_key": "test"})
    app.dependency_overrides[get_settings] = lambda: settings
    repo_id = index(client)["repository"]["id"]
    _make_private(session_factory, repo_id)

    response = client.post(
        "/api/chat", json={"repository_id": repo_id, "question": "How does `authenticate` work?"}
    )

    assert response.status_code == 200, response.text
    assert chat_model.calls
