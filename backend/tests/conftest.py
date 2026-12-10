import os

# Configure the app for tests before any app module reads settings.
os.environ.update(
    {
        "DATABASE_URL": "sqlite://",
        "OPENAI_API_KEY": "test-key-not-used",
        "MIN_RELEVANCE_SCORE": "0.1",
        "LOG_LEVEL": "WARNING",
    }
)

import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings, get_settings
from app.core.providers import get_chat_model, get_embedder, get_rate_limiter, get_vector_store
from app.core.ratelimit import MemoryRateLimiter
from app.db.models import Base
from app.db.session import get_db
from app.ingestion.pipeline import IndexingDeps, run_index_job
from app.ingestion.tokens import get_tokenizer
from app.main import app
from app.vectorstore.qdrant_store import QdrantVectorStore
from app.worker.dispatch import get_job_dispatcher
from tests.fakes import FakeChatModel, FakeEmbedder, LocalFetcher, RecordingDispatcher
from tests.fixture_repo import build_fixture_repo

# Sample repositories analysed by the tests; their own test files are data, not tests to run.
collect_ignore_glob = ["fixtures/*"]


@pytest.fixture
def settings() -> Settings:
    return get_settings()


@pytest.fixture
def engine() -> Iterator[Engine]:
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)

    @event.listens_for(engine, "connect")
    def _enable_foreign_keys(dbapi_connection, _):  # type: ignore[no-untyped-def]
        dbapi_connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@pytest.fixture
def embedder() -> FakeEmbedder:
    return FakeEmbedder()


@pytest.fixture
def store(embedder: FakeEmbedder) -> QdrantVectorStore:
    return QdrantVectorStore(QdrantClient(":memory:"), f"test_{uuid.uuid4().hex[:8]}", embedder.dimension)


@pytest.fixture
def fixture_repo(tmp_path: Path) -> Path:
    return build_fixture_repo(tmp_path)


@pytest.fixture
def fetcher(fixture_repo: Path) -> LocalFetcher:
    return LocalFetcher(fixture_repo)


@pytest.fixture
def deps(
    session_factory: sessionmaker[Session],
    fetcher: LocalFetcher,
    embedder: FakeEmbedder,
    store: QdrantVectorStore,
    settings: Settings,
) -> IndexingDeps:
    return IndexingDeps(
        session_factory=session_factory,
        fetcher=fetcher,
        embedder=embedder,
        store=store,
        tokenizer=get_tokenizer(settings.embedding_model),
        settings=settings,
    )


@pytest.fixture
def chat_model() -> FakeChatModel:
    return FakeChatModel()


@pytest.fixture
def dispatcher(deps: IndexingDeps) -> RecordingDispatcher:
    """Runs jobs inline, the way the Celery worker would, unless `run_inline` is turned off."""
    return RecordingDispatcher(lambda job_id: run_index_job(job_id, deps))


@pytest.fixture
def limiter() -> MemoryRateLimiter:
    return MemoryRateLimiter()


@pytest.fixture
def client(
    session_factory: sessionmaker[Session],
    store: QdrantVectorStore,
    embedder: FakeEmbedder,
    chat_model: FakeChatModel,
    dispatcher: RecordingDispatcher,
    limiter: MemoryRateLimiter,
) -> Iterator[TestClient]:
    def _db() -> Iterator[Session]:
        with session_factory() as db:
            yield db

    app.dependency_overrides.update(
        {
            get_db: _db,
            get_vector_store: lambda: store,
            get_embedder: lambda: embedder,
            get_chat_model: lambda: chat_model,
            get_job_dispatcher: lambda: dispatcher,
            get_rate_limiter: lambda: limiter,
        }
    )
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
