"""The indexing pipeline: fetch → collect files → chunk → persist → embed → upsert.

Runs inside a Celery worker in production and directly in tests. Every dependency is passed in.
Job progress is committed as it goes so the API can report it while the job runs.
"""

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.models import Chunk, IndexJob, JobStatus, Repository, RepositoryStatus, SourceFile, utcnow
from app.embeddings.base import Embedder, EmbeddingError
from app.ingestion.chunking import window_chunks
from app.ingestion.fetch import FetchError, RepositoryFetcher
from app.ingestion.files import IngestionLimitExceeded, collect_source_files
from app.ingestion.tokens import Tokenizer
from app.ingestion.urls import parse_github_url
from app.vectorstore.qdrant_store import QdrantVectorStore, VectorPoint, VectorStoreConfigError

logger = logging.getLogger(__name__)

EMBED_BATCH = 256  # chunks per embed+upsert+progress-commit cycle


class IndexingError(Exception):
    """A user-facing indexing failure."""


# Errors whose message is safe and useful to show to the user verbatim.
USER_FACING_ERRORS = (
    FetchError,
    IngestionLimitExceeded,
    IndexingError,
    EmbeddingError,
    VectorStoreConfigError,
)


@dataclass
class IndexingDeps:
    session_factory: Callable[[], Session]
    fetcher: RepositoryFetcher
    embedder: Embedder
    store: QdrantVectorStore
    tokenizer: Tokenizer
    settings: Settings


def embedding_input(chunk: Chunk) -> str:
    """Prefix chunk text with its location: the path carries real signal for code search."""
    return f"File: {chunk.path} ({chunk.language})\n\n{chunk.text}"


def run_index_job(job_id: uuid.UUID, deps: IndexingDeps) -> None:
    with deps.session_factory() as db:
        job = db.get(IndexJob, job_id)
        if job is None:
            logger.warning("Index job %s does not exist; skipping", job_id)
            return
        if not JobStatus(job.status).is_active:
            logger.info("Index job %s already finished (%s); skipping", job_id, job.status)
            return
        repo = job.repository
        if job.started_at is not None:
            # Redelivered after a worker crash mid-run. Partial state is unknown: fail the job
            # explicitly rather than leave it "running" forever. The user can re-index.
            logger.warning("Index job %s was interrupted; marking it failed", job_id)
            _fail(db, job_id, "Indexing was interrupted. Start a new index.", keep_ready=False)
            return
        previously_ready = repo.status == RepositoryStatus.READY
        index_replaced = False
        logger.info("Indexing %s (job %s)", repo.full_name, job.id)
        try:
            job.status, job.started_at = JobStatus.CLONING, utcnow()
            repo.status = RepositoryStatus.INDEXING
            db.commit()

            with deps.fetcher(parse_github_url(repo.source_url)) as checkout:
                job.status = JobStatus.PARSING
                db.commit()
                collected = collect_source_files(
                    checkout.root,
                    max_file_bytes=deps.settings.max_file_bytes,
                    max_files=deps.settings.max_files,
                )
                commit_sha = checkout.commit_sha
            logger.info(
                "Collected %d files from %s (skipped: %s)",
                len(collected.documents),
                repo.full_name,
                dict(collected.skipped),
            )
            if not collected.documents:
                raise IndexingError("No indexable source files were found in the repository.")

            files: list[SourceFile] = []
            chunks: list[Chunk] = []
            for doc in collected.documents:
                source_file = SourceFile(
                    id=uuid.uuid4(),
                    repository_id=repo.id,
                    path=doc.path,
                    language=doc.language,
                    sha256=doc.sha256,
                    size_bytes=doc.size_bytes,
                    line_count=doc.line_count,
                    content=doc.content,
                )
                files.append(source_file)
                for piece in window_chunks(
                    doc.content,
                    max_lines=deps.settings.chunk_lines,
                    overlap=deps.settings.chunk_overlap,
                    max_tokens=deps.settings.chunk_max_tokens,
                    tokenizer=deps.tokenizer,
                ):
                    chunks.append(
                        Chunk(
                            id=uuid.uuid4(),
                            repository_id=repo.id,
                            file_id=source_file.id,
                            path=doc.path,
                            language=doc.language,
                            start_line=piece.start_line,
                            end_line=piece.end_line,
                            kind="window",
                            token_count=piece.token_count,
                            text=piece.text,
                        )
                    )
                if len(chunks) > deps.settings.max_chunks:
                    raise IngestionLimitExceeded(
                        f"The repository produces more than {deps.settings.max_chunks} chunks."
                    )

            # Replace the previous index for this repository (if any).
            deps.store.ensure_collection()
            deps.store.delete_repository(repo.id)
            db.execute(delete(Chunk).where(Chunk.repository_id == repo.id))
            db.execute(delete(SourceFile).where(SourceFile.repository_id == repo.id))
            index_replaced = True
            db.add_all(files)
            db.flush()
            db.add_all(chunks)
            job.status = JobStatus.EMBEDDING
            job.files_indexed, job.chunks_total = len(files), len(chunks)
            db.commit()

            for start in range(0, len(chunks), EMBED_BATCH):
                batch = chunks[start : start + EMBED_BATCH]
                vectors = deps.embedder.embed([embedding_input(c) for c in batch])
                if len(vectors) != len(batch):
                    raise IndexingError("The embedding provider returned an unexpected number of vectors.")
                deps.store.upsert(
                    [
                        VectorPoint(
                            id=c.id,
                            vector=v,
                            payload={
                                "repository_id": str(repo.id),
                                "chunk_id": str(c.id),
                                "path": c.path,
                                "language": c.language,
                                "start_line": c.start_line,
                                "end_line": c.end_line,
                            },
                        )
                        for c, v in zip(batch, vectors, strict=True)
                    ]
                )
                job.chunks_embedded += len(batch)
                db.commit()

            repo.status = RepositoryStatus.READY
            repo.commit_sha = commit_sha
            repo.file_count, repo.chunk_count = len(files), len(chunks)
            repo.indexed_at = utcnow()
            job.status, job.finished_at = JobStatus.SUCCEEDED, utcnow()
            db.commit()
            logger.info("Indexed %s: %d files, %d chunks", repo.full_name, len(files), len(chunks))
        except USER_FACING_ERRORS as exc:
            logger.warning("Index job %s failed: %s", job_id, exc)
            _fail(db, job_id, str(exc), keep_ready=previously_ready and not index_replaced)
        except Exception:
            logger.exception("Index job %s crashed", job_id)
            _fail(
                db,
                job_id,
                "Unexpected error while indexing. See the worker logs.",
                keep_ready=previously_ready and not index_replaced,
            )


def fail_unstarted_job(session_factory: Callable[[], Session], job_id: uuid.UUID, message: str) -> None:
    """Fail a job that could not start (e.g. the worker is misconfigured). The previous index,
    if any, was never touched, so a ready repository stays ready."""
    with session_factory() as db:
        job = db.get(IndexJob, job_id)
        if job is None or not JobStatus(job.status).is_active:
            return
        _fail(db, job_id, message, keep_ready=job.repository.status == RepositoryStatus.READY)


INTERRUPTED_MESSAGE = "Indexing was interrupted because the worker restarted. Start a new index."


def recover_interrupted_jobs(session_factory: Callable[[], Session]) -> int:
    """Fail every job that a worker had started but not finished.

    Called when a worker starts. In a deployment with a single worker service, a job still in
    a running state at that moment belonged to a worker that died (a restart or crash), so it
    is failed immediately instead of blocking re-indexing until the broker redelivers it.
    Queued jobs are left alone: their messages are still in the broker. Returns the count.
    """
    running = (JobStatus.CLONING, JobStatus.PARSING, JobStatus.EMBEDDING)
    with session_factory() as db:
        ids = list(db.scalars(select(IndexJob.id).where(IndexJob.status.in_(running))))
        for job_id in ids:
            logger.warning("Index job %s was interrupted by a worker restart; marking it failed", job_id)
            _fail(db, job_id, INTERRUPTED_MESSAGE, keep_ready=False)
    return len(ids)


def _fail(db: Session, job_id: uuid.UUID, message: str, *, keep_ready: bool) -> None:
    db.rollback()
    job = db.get(IndexJob, job_id)
    if job is None:  # the repository was deleted mid-run
        return
    job.status, job.error, job.finished_at = JobStatus.FAILED, message, utcnow()
    repo: Repository = job.repository
    # If the failure happened before the old index was touched, it is still intact and usable.
    repo.status = RepositoryStatus.READY if keep_ready else RepositoryStatus.FAILED
    db.commit()
