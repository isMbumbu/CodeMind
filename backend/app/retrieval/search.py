"""Retrieval over the served snapshot of a repository.

`retrieve` picks the method: semantic (vector) search once the snapshot's vectors are complete,
keyword (BM25) search before that, and keyword search as a fallback when the embedding
provider cannot embed the question (for example while an index job uses the whole quota).
Every result is hydrated from PostgreSQL, so nothing is cited that the database does not hold.
"""

import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Chunk, Snapshot
from app.embeddings.base import Embedder, EmbeddingError
from app.retrieval.keyword import KeywordIndexCache
from app.vectorstore.qdrant_store import QdrantVectorStore

logger = logging.getLogger(__name__)

RetrievalMode = Literal["semantic", "keyword"]

VECTORS_PENDING_NOTE = (
    "Semantic search is still being built for this commit; these results come from keyword search."
)
PROVIDER_DOWN_NOTE = (
    "The embedding provider could not process the question; these results come from keyword search."
)


@dataclass(frozen=True)
class RetrievedChunk:
    chunk_id: uuid.UUID
    path: str
    language: str
    start_line: int
    end_line: int
    text: str
    # Cosine similarity for semantic results; None for keyword results (BM25 scores are not
    # comparable across questions, so they are not shown as a relevance figure).
    score: float | None
    matched_terms: tuple[str, ...] = ()


@dataclass(frozen=True)
class Retrieval:
    mode: RetrievalMode
    chunks: list[RetrievedChunk]
    note: str | None = None  # why keyword search was used, when the user would expect semantic


def retrieve(
    db: Session,
    *,
    store: QdrantVectorStore,
    embedder: Embedder,
    keyword_cache: KeywordIndexCache,
    snapshot: Snapshot,
    query: str,
    top_k: int,
    min_score: float,
) -> Retrieval:
    keyword_args = (db, keyword_cache, snapshot.repository_id, snapshot.id, query, top_k)
    if not snapshot.semantic_ready:
        return Retrieval("keyword", keyword_search(*keyword_args), VECTORS_PENDING_NOTE)
    try:
        chunks = semantic_search(
            db,
            store=store,
            embedder=embedder,
            repository_id=snapshot.repository_id,
            snapshot_id=snapshot.id,
            query=query,
            top_k=top_k,
            min_score=min_score,
        )
    except EmbeddingError as exc:
        logger.warning("Query embedding failed (%s); answering from keyword search", exc)
        return Retrieval("keyword", keyword_search(*keyword_args), PROVIDER_DOWN_NOTE)
    return Retrieval("semantic", chunks)


def semantic_search(
    db: Session,
    *,
    store: QdrantVectorStore,
    embedder: Embedder,
    repository_id: uuid.UUID,
    snapshot_id: uuid.UUID,
    query: str,
    top_k: int,
    min_score: float,
) -> list[RetrievedChunk]:
    """Vector search scoped to one snapshot of one repository, hydrated from PostgreSQL."""
    [vector] = embedder.embed([query], purpose="query")
    hits = [h for h in store.search(repository_id, snapshot_id, vector, limit=top_k) if h.score >= min_score]
    by_id = _load(db, repository_id, snapshot_id, [uuid.UUID(h.id) for h in hits])
    results = []
    for hit in hits:
        chunk = by_id.get(uuid.UUID(hit.id))
        if chunk is None:  # vector without a backing row (stale index): never cite it
            continue
        results.append(_retrieved(chunk, score=hit.score))
    return results


def keyword_search(
    db: Session,
    cache: KeywordIndexCache,
    repository_id: uuid.UUID,
    snapshot_id: uuid.UUID,
    query: str,
    top_k: int,
) -> list[RetrievedChunk]:
    """BM25 over the snapshot's chunks (path and text), hydrated from PostgreSQL."""

    def documents() -> list[tuple[uuid.UUID, str]]:
        rows = db.execute(
            select(Chunk.id, Chunk.path, Chunk.text).where(
                Chunk.repository_id == repository_id, Chunk.snapshot_id == snapshot_id
            )
        ).all()
        return [(chunk_id, f"{path}\n{text}") for chunk_id, path, text in rows]

    hits = cache.get(snapshot_id, documents).search(query, top_k)
    by_id = _load(db, repository_id, snapshot_id, [h.chunk_id for h in hits])
    return [
        _retrieved(by_id[h.chunk_id], score=None, matched_terms=h.matched_terms)
        for h in hits
        if h.chunk_id in by_id
    ]


def _load(
    db: Session, repository_id: uuid.UUID, snapshot_id: uuid.UUID, ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, Chunk]:
    if not ids:
        return {}
    rows = db.scalars(
        select(Chunk).where(
            Chunk.repository_id == repository_id, Chunk.snapshot_id == snapshot_id, Chunk.id.in_(ids)
        )
    ).all()
    return {row.id: row for row in rows}


def _retrieved(chunk: Chunk, *, score: float | None, matched_terms: tuple[str, ...] = ()) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=chunk.id,
        path=chunk.path,
        language=chunk.language,
        start_line=chunk.start_line,
        end_line=chunk.end_line,
        text=chunk.text,
        score=score,
        matched_terms=matched_terms,
    )
