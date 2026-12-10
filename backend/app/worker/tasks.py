import logging
import uuid

from app.core.config import get_settings
from app.core.providers import ConfigurationError, get_embedder, get_installation_tokens, get_vector_store
from app.db.session import get_session_factory
from app.ingestion.fetch import GitCloneFetcher
from app.ingestion.pipeline import IndexingDeps, fail_unstarted_job, run_index_job
from app.ingestion.tokens import get_tokenizer
from app.worker.celery_app import celery_app

logger = logging.getLogger(__name__)


def build_deps() -> IndexingDeps:
    settings = get_settings()
    return IndexingDeps(
        session_factory=get_session_factory(),
        fetcher=GitCloneFetcher(
            timeout_seconds=settings.clone_timeout_seconds, max_file_bytes=settings.max_file_bytes
        ),
        embedder=get_embedder(),
        store=get_vector_store(),
        tokenizer=get_tokenizer(settings.embedding_model),
        settings=settings,
        tokens=get_installation_tokens(),
    )


def execute(job_id: uuid.UUID) -> None:
    try:
        deps = build_deps()
    except ConfigurationError as exc:
        logger.error("Worker misconfigured, failing job %s: %s", job_id, exc)
        fail_unstarted_job(get_session_factory(), job_id, f"The indexing worker is misconfigured: {exc}")
        return
    run_index_job(job_id, deps)


@celery_app.task(name="codemind.index_repository")
def index_repository(job_id: str) -> None:
    execute(uuid.UUID(job_id))
