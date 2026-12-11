"""The indexing pipeline: fetch → collect files → chunk → persist → (serve) → embed → upsert → activate.

Runs inside a Celery worker in production and directly in tests. Every dependency is passed in.
Job progress is committed as it goes so the API can report it while the job runs.
"""

import hashlib
import json
import logging
import uuid
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.analysis.extract import ANALYZED_LANGUAGES
from app.analysis.facts import ANALYZER_VERSION, FileFacts
from app.analysis.service import analyze_file, is_config, store_graph
from app.core.config import Settings
from app.db.models import (
    Chunk,
    IndexJob,
    JobStatus,
    Repository,
    RepositoryStatus,
    Snapshot,
    SnapshotStatus,
    SourceFile,
    utcnow,
)
from app.embeddings.base import Embedder, EmbeddingError
from app.github_app.api import GitHubAppError
from app.github_app.service import AppNotConfigured, InstallationTokens, InstallationUnavailable
from app.ingestion.chunking import Definition, symbol_chunks, window_chunks
from app.ingestion.fetch import FetchError, RepositoryFetcher
from app.ingestion.files import IngestionLimitExceeded, SourceDocument, collect_source_files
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
    # Read-only tokens for private repositories (None when the GitHub App is not enabled).
    tokens: InstallationTokens | None = None


def _read_token(db: Session, repo: Repository, deps: IndexingDeps) -> str | None:
    if repo.installation_id is None and not repo.private:
        return None  # public: cloned anonymously
    if deps.tokens is None:
        raise IndexingError("Private repositories need the GitHub App, which is not enabled on this server.")
    try:
        return deps.tokens.for_repository(db, repo)
    except (InstallationUnavailable, AppNotConfigured, GitHubAppError) as exc:
        raise IndexingError(str(exc)) from exc


def embedding_input(chunk: Chunk) -> str:
    """Prefix chunk text with its location: the path carries real signal for code search."""
    return f"File: {chunk.path} ({chunk.language})\n\n{chunk.text}"


# Bump when chunking or `embedding_input` changes, so old chunks and vectors are not reused.
CHUNKER_VERSION = "window-v1"
# Symbol chunks follow the analyser's definitions, so its version is part of the chunker's.
SYMBOL_CHUNKER_VERSION = f"symbol-v1+analyzer-{ANALYZER_VERSION}"


def index_signature(settings: Settings, embedder: Embedder, store: QdrantVectorStore) -> str:
    """Everything that decides which files are indexed, where chunks start and end, and what
    their vectors are. Two snapshots with the same signature have interchangeable chunks."""
    parts = {
        "chunker": SYMBOL_CHUNKER_VERSION if settings.chunking_strategy == "symbol" else CHUNKER_VERSION,
        "chunk_lines": settings.chunk_lines,
        "chunk_overlap": settings.chunk_overlap,
        "chunk_max_tokens": settings.chunk_max_tokens,
        "max_file_bytes": settings.max_file_bytes,
        "max_files": settings.max_files,
        "embedding_model": embedder.model,
        "embedding_dimensions": store.dimension,
        "embedding_document_prefix": settings.embedding_document_prefix,
        "collection": store.collection,
    }
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def run_index_job(job_id: uuid.UUID, deps: IndexingDeps) -> None:
    """Index the repository's current commit into a new snapshot.

    The snapshot being served is never modified: the new one is built beside it and becomes
    active in one commit, so answers keep working during re-indexing and after a failure.
    When nothing fully embedded is being served (a first index, or one whose embedding never
    finished), the new snapshot is served as soon as its files and chunks are saved, answering
    with keyword search until its vectors are complete.
    Files unchanged since the active snapshot (same path and content hash, same signature)
    reuse its chunks and vectors instead of being re-embedded.
    """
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
            _fail(db, job_id, "Indexing was interrupted. Start a new index.", store=deps.store)
            return
        logger.info("Indexing %s (job %s)", repo.full_name, job.id)
        try:
            job.status, job.started_at = JobStatus.CLONING, utcnow()
            repo.status = RepositoryStatus.INDEXING
            db.commit()

            with deps.fetcher(parse_github_url(repo.source_url), _read_token(db, repo, deps)) as checkout:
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

            signature = index_signature(deps.settings, deps.embedder, deps.store)
            active = db.get(Snapshot, repo.active_snapshot_id) if repo.active_snapshot_id else None
            reusable = active if active is not None and active.index_signature == signature else None
            if reusable is not None and reusable.commit_sha == commit_sha and reusable.semantic_ready:
                _finish_up_to_date(db, job, repo, reusable)
                return
            _build_snapshot(db, deps, job, repo, collected.documents, commit_sha, signature, reusable)
        except USER_FACING_ERRORS as exc:
            logger.warning("Index job %s failed: %s", job_id, exc)
            _fail(db, job_id, str(exc), store=deps.store)
            return
        except Exception:
            logger.exception("Index job %s crashed", job_id)
            _fail(db, job_id, "Unexpected error while indexing. See the worker logs.", store=deps.store)
            return
        try:
            prune_snapshots(db, deps.store, repo.id, keep=deps.settings.snapshots_retained)
        except Exception:  # the new index is live; a failed clean-up is retried next time
            db.rollback()
            logger.exception("Could not prune old snapshots of %s", repo.full_name)


def _finish_up_to_date(db: Session, job: IndexJob, repo: Repository, snapshot: Snapshot) -> None:
    """The active snapshot already indexes this commit with the same settings: nothing to do."""
    job.snapshot_id = snapshot.id
    job.files_indexed = job.files_reused = snapshot.file_count
    job.chunks_total = job.chunks_embedded = job.chunks_reused = snapshot.chunk_count
    job.status, job.finished_at = JobStatus.SUCCEEDED, utcnow()
    repo.status = RepositoryStatus.READY
    db.commit()
    logger.info("%s is already indexed at %s; nothing to re-embed", repo.full_name, snapshot.commit_sha[:12])


def _build_snapshot(
    db: Session,
    deps: IndexingDeps,
    job: IndexJob,
    repo: Repository,
    documents: list[SourceDocument],
    commit_sha: str,
    signature: str,
    reusable: Snapshot | None,
) -> None:
    snapshot = Snapshot(
        id=uuid.uuid4(), repository_id=repo.id, commit_sha=commit_sha, index_signature=signature
    )
    db.add(snapshot)
    db.flush()
    job.snapshot_id = snapshot.id
    db.commit()

    # Unchanged files: same path and same content hash in the reusable snapshot.
    previous_files: dict[str, tuple[str, uuid.UUID]] = {}
    previous_facts: dict[str, tuple[str, str]] = {}  # path -> (sha256, facts JSON) of this analyzer
    previous_chunks: dict[uuid.UUID, list[Chunk]] = defaultdict(list)
    if reusable is not None:
        for path, sha256, file_id, facts_json, facts_version in db.execute(
            select(
                SourceFile.path,
                SourceFile.sha256,
                SourceFile.id,
                SourceFile.facts,
                SourceFile.facts_version,
            ).where(SourceFile.snapshot_id == reusable.id)
        ):
            previous_files[path] = (sha256, file_id)
            if facts_json and facts_version == ANALYZER_VERSION:
                previous_facts[path] = (sha256, facts_json)
        for old in db.scalars(
            select(Chunk).where(Chunk.snapshot_id == reusable.id).order_by(Chunk.start_line)
        ):
            previous_chunks[old.file_id].append(old)

    files: list[SourceFile] = []
    file_facts: dict[str, FileFacts] = {}
    configs: dict[str, str] = {}
    chunks: list[Chunk] = []
    copied_from: dict[uuid.UUID, uuid.UUID] = {}  # new chunk id -> reused chunk id (= its point id)
    for doc in documents:
        source_file = SourceFile(
            id=uuid.uuid4(),
            repository_id=repo.id,
            snapshot_id=snapshot.id,
            path=doc.path,
            language=doc.language,
            sha256=doc.sha256,
            size_bytes=doc.size_bytes,
            line_count=doc.line_count,
            content=doc.content,
        )
        files.append(source_file)
        # Static analysis: an unchanged file keeps its facts; others are parsed (milliseconds each).
        if is_config(doc.path):
            configs[doc.path] = doc.content
        reused_facts = previous_facts.get(doc.path)
        if reused_facts is not None and reused_facts[0] == doc.sha256:
            source_file.facts, source_file.facts_version = reused_facts[1], ANALYZER_VERSION
            file_facts[doc.path] = FileFacts.from_json(reused_facts[1])
        elif doc.language in ANALYZED_LANGUAGES and (
            found := analyze_file(doc.path, doc.language, doc.content)
        ):
            source_file.facts, source_file.facts_version = found.to_json(), ANALYZER_VERSION
            file_facts[doc.path] = found
        previous = previous_files.get(doc.path)
        if previous is not None and previous[0] == doc.sha256 and previous_chunks.get(previous[1]):
            job.files_reused += 1
            for old in previous_chunks[previous[1]]:
                chunk = _new_chunk(source_file, old.start_line, old.end_line, old.token_count, old.text)
                copied_from[chunk.id] = old.id
                chunks.append(chunk)
        else:
            facts = file_facts.get(doc.path)
            cfg = deps.settings
            pieces = (
                symbol_chunks(
                    doc.content,
                    [Definition(s.qualname, s.start_line, s.end_line, s.parent) for s in facts.symbols],
                    max_lines=cfg.chunk_lines,
                    overlap=cfg.chunk_overlap,
                    max_tokens=cfg.chunk_max_tokens,
                    tokenizer=deps.tokenizer,
                )
                if cfg.chunking_strategy == "symbol" and facts is not None and facts.symbols
                else window_chunks(
                    doc.content,
                    max_lines=cfg.chunk_lines,
                    overlap=cfg.chunk_overlap,
                    max_tokens=cfg.chunk_max_tokens,
                    tokenizer=deps.tokenizer,
                )
            )
            for piece in pieces:
                chunks.append(
                    _new_chunk(source_file, piece.start_line, piece.end_line, piece.token_count, piece.text)
                )
        if len(chunks) > deps.settings.max_chunks:
            raise IngestionLimitExceeded(
                f"The repository produces more than {deps.settings.max_chunks} chunks."
            )

    db.add_all(files)
    db.flush()
    try:
        _graph, stats = store_graph(db, snapshot.id, file_facts, configs)
        logger.info(
            "Code graph for %s: %d definitions, %d edges (%d ms)",
            repo.full_name,
            stats.symbols,
            stats.edges,
            stats.build_ms,
        )
    except Exception:  # the graph is an addition: indexing and answering work without it
        logger.exception(
            "Building the code graph of %s failed; it will be retried on first use", repo.full_name
        )
    db.add_all(chunks)
    job.status = JobStatus.EMBEDDING
    job.files_indexed, job.chunks_total = len(files), len(chunks)
    db.commit()

    # Embedding is the slow part (minutes on a free-tier quota). Serve the snapshot now, with
    # keyword search, unless a fully embedded one is being served: that one keeps serving until
    # this one is complete, so a re-index never makes answers worse while it runs.
    serving = db.get(Snapshot, repo.active_snapshot_id) if repo.active_snapshot_id else None
    served_early = serving is None or not serving.semantic_ready
    if served_early:
        _activate(repo, snapshot, commit_sha, len(files), len(chunks), utcnow())
        db.commit()
        logger.info("Serving %s at %s with keyword search while it embeds", repo.full_name, commit_sha[:12])

    if repo.private and not deps.settings.embeddings_are_local:
        # Private code is never sent to a hosted embedding model (app/core/privacy.py): the
        # snapshot is served with keyword search only.
        if not served_early:
            _activate(repo, snapshot, commit_sha, len(files), len(chunks), utcnow())
        repo.status = RepositoryStatus.READY
        job.status, job.finished_at = JobStatus.SUCCEEDED, utcnow()
        db.commit()
        logger.info("Indexed private %s with keyword search only (hosted embedding model)", repo.full_name)
        return

    deps.store.ensure_collection()
    to_embed = [c for c in chunks if c.id not in copied_from]
    copies = [c for c in chunks if c.id in copied_from]
    for start in range(0, len(copies), EMBED_BATCH):
        batch = copies[start : start + EMBED_BATCH]
        stored = deps.store.get_vectors([copied_from[c.id] for c in batch])
        points = []
        for chunk in batch:
            vector = stored.get(copied_from[chunk.id])
            if vector is None:  # the old point is gone (e.g. a lost Qdrant volume): embed again
                to_embed.append(chunk)
            else:
                points.append(_point(chunk, vector))
        deps.store.upsert(points)
        job.chunks_embedded += len(points)
        job.chunks_reused += len(points)
        db.commit()

    for start in range(0, len(to_embed), EMBED_BATCH):
        batch = to_embed[start : start + EMBED_BATCH]
        vectors = deps.embedder.embed([embedding_input(c) for c in batch])
        if len(vectors) != len(batch):
            raise IndexingError("The embedding provider returned an unexpected number of vectors.")
        deps.store.upsert([_point(c, v) for c, v in zip(batch, vectors, strict=True)])
        job.chunks_embedded += len(batch)
        db.commit()

    # Every vector is stored. One commit turns on semantic search for the snapshot and, if it
    # was not served early, makes it the one every request reads.
    now = utcnow()
    snapshot.embedded_at = now
    if not served_early:
        _activate(repo, snapshot, commit_sha, len(files), len(chunks), now)
    repo.status = RepositoryStatus.READY
    job.status, job.finished_at = JobStatus.SUCCEEDED, now
    db.commit()
    logger.info(
        "Indexed %s at %s: %d files (%d unchanged), %d chunks (%d vectors reused)",
        repo.full_name,
        commit_sha[:12],
        len(files),
        job.files_reused,
        len(chunks),
        job.chunks_reused,
    )


def _activate(
    repo: Repository, snapshot: Snapshot, commit_sha: str, file_count: int, chunk_count: int, now: datetime
) -> None:
    """Make `snapshot` the one every request reads (takes effect when the caller commits)."""
    snapshot.status = SnapshotStatus.READY
    snapshot.file_count, snapshot.chunk_count, snapshot.indexed_at = file_count, chunk_count, now
    repo.active_snapshot_id = snapshot.id
    repo.commit_sha = commit_sha
    repo.file_count, repo.chunk_count = file_count, chunk_count
    repo.indexed_at = now


def _new_chunk(source_file: SourceFile, start_line: int, end_line: int, token_count: int, text: str) -> Chunk:
    return Chunk(
        id=uuid.uuid4(),
        repository_id=source_file.repository_id,
        snapshot_id=source_file.snapshot_id,
        file_id=source_file.id,
        path=source_file.path,
        language=source_file.language,
        start_line=start_line,
        end_line=end_line,
        kind="window",
        token_count=token_count,
        text=text,
    )


def _point(chunk: Chunk, vector: list[float]) -> VectorPoint:
    return VectorPoint(
        id=chunk.id,
        vector=vector,
        payload={
            "repository_id": str(chunk.repository_id),
            "snapshot_id": str(chunk.snapshot_id),
            "chunk_id": str(chunk.id),
            "path": chunk.path,
            "language": chunk.language,
            "start_line": chunk.start_line,
            "end_line": chunk.end_line,
        },
    )


def prune_snapshots(db: Session, store: QdrantVectorStore, repository_id: uuid.UUID, *, keep: int) -> int:
    """Delete ready snapshots beyond the newest `keep` (the active one is always kept), with
    their files, chunks and vectors. Returns how many were deleted."""
    repo = db.get(Repository, repository_id)
    if repo is None:
        return 0
    ready = db.scalars(
        select(Snapshot)
        .where(Snapshot.repository_id == repository_id, Snapshot.status == SnapshotStatus.READY)
        .order_by(Snapshot.indexed_at.desc(), Snapshot.created_at.desc())
    ).all()
    kept = {repo.active_snapshot_id}
    for snap in ready:
        if len(kept) >= keep:
            break
        kept.add(snap.id)
    doomed = [snap.id for snap in ready if snap.id not in kept]
    for snapshot_id in doomed:
        store.delete_snapshot(repository_id, snapshot_id)  # vectors first: rows are the truth
        db.execute(delete(Snapshot).where(Snapshot.id == snapshot_id))
        db.commit()
        logger.info("Deleted old snapshot %s of repository %s", snapshot_id, repository_id)
    return len(doomed)


def tag_legacy_vectors(session_factory: Callable[[], Session], store: QdrantVectorStore) -> None:
    """Vectors written before snapshots existed have no `snapshot_id` and so are invisible to
    search. Give them the id of the snapshot the database migration created for them."""
    with session_factory() as db:
        rows = db.execute(
            select(Repository.id, Repository.active_snapshot_id).where(
                Repository.active_snapshot_id.is_not(None)
            )
        ).all()
    for repository_id, snapshot_id in rows:
        if snapshot_id is not None:
            store.tag_untagged_points(repository_id, snapshot_id)


def fail_unstarted_job(session_factory: Callable[[], Session], job_id: uuid.UUID, message: str) -> None:
    """Fail a job that could not start (e.g. the worker is misconfigured). The active
    snapshot, if any, was never touched, so a ready repository stays ready."""
    with session_factory() as db:
        job = db.get(IndexJob, job_id)
        if job is None or not JobStatus(job.status).is_active:
            return
        _fail(db, job_id, message, store=None)


INTERRUPTED_MESSAGE = "Indexing was interrupted because the worker restarted. Start a new index."


def recover_interrupted_jobs(
    session_factory: Callable[[], Session], store: QdrantVectorStore | None = None
) -> int:
    """Fail every job that a worker had started but not finished.

    Called when a worker starts. In a deployment with a single worker service, a job still in
    a running state at that moment belonged to a worker that died (a restart or crash), so it
    is failed immediately instead of blocking re-indexing until the broker redelivers it.
    Queued jobs are left alone: their messages are still in the broker. The half-built
    snapshot of each failed job is discarded. Returns the count.
    """
    running = (JobStatus.CLONING, JobStatus.PARSING, JobStatus.EMBEDDING)
    with session_factory() as db:
        ids = list(db.scalars(select(IndexJob.id).where(IndexJob.status.in_(running))))
        for job_id in ids:
            logger.warning("Index job %s was interrupted by a worker restart; marking it failed", job_id)
            _fail(db, job_id, INTERRUPTED_MESSAGE, store=store)
    return len(ids)


def _fail(db: Session, job_id: uuid.UUID, message: str, *, store: QdrantVectorStore | None) -> None:
    db.rollback()
    job = db.get(IndexJob, job_id)
    if job is None:  # the repository was deleted mid-run
        return
    repo: Repository = job.repository
    building = db.get(Snapshot, job.snapshot_id) if job.snapshot_id else None
    if (
        building is not None
        and building.status == SnapshotStatus.BUILDING
        and building.id != repo.active_snapshot_id
    ):
        job.snapshot_id = None
        db.flush()
        _discard_snapshot(db, store, repo.id, building.id)
    job.status, job.error, job.finished_at = JobStatus.FAILED, message, utcnow()
    # The active snapshot is never modified by a job, so if there is one it is still intact.
    repo.status = RepositoryStatus.READY if repo.active_snapshot_id else RepositoryStatus.FAILED
    db.commit()


def _discard_snapshot(
    db: Session, store: QdrantVectorStore | None, repository_id: uuid.UUID, snapshot_id: uuid.UUID
) -> None:
    """Delete a snapshot that never became active. Its vectors are invisible to search either
    way (no request reads a building snapshot); deleting them only reclaims space."""
    if store is not None:
        try:
            store.delete_snapshot(repository_id, snapshot_id)
        except Exception:
            logger.exception("Could not delete the vectors of discarded snapshot %s", snapshot_id)
    else:
        logger.warning(
            "Discarding snapshot %s without a vector store: its vectors stay orphaned", snapshot_id
        )
    db.execute(delete(Snapshot).where(Snapshot.id == snapshot_id))
