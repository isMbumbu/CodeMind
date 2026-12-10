"""Retrieval over the served snapshot of a repository.

`retrieve` picks the method:

- hybrid, once the snapshot's vectors are complete: vector and keyword (BM25) results fused by
  reciprocal rank (RRF). Embeddings find code that answers in other words; keywords find exact
  identifiers, file names and error strings that embeddings blur;
- keyword search before the vectors exist, and as a fallback when the embedding provider cannot
  embed the question (for example while an index job uses the whole quota).

Every result is hydrated from PostgreSQL, so nothing is cited that the database does not hold.
"""

import logging
import re
import uuid
from collections import defaultdict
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

RetrievalMode = Literal["hybrid", "semantic", "keyword"]
RetrievalMethod = Literal["hybrid", "semantic"]  # what to use once vectors exist

# Reciprocal rank fusion: score = sum over methods of 1 / (RRF_K + rank). 60 is the constant from
# Cormack et al. (2009); it keeps one method's top hit from dominating the other's list.
RRF_K = 60
# Each method contributes this many candidates per result requested.
CANDIDATES_PER_RESULT = 2
_CODE_TERM = re.compile(r"_|[a-z][A-Z]|\.")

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
    method: RetrievalMethod = "hybrid",
) -> Retrieval:
    if not snapshot.semantic_ready:
        keyword = keyword_search(db, keyword_cache, snapshot.repository_id, snapshot.id, query, top_k)
        return Retrieval("keyword", keyword, VECTORS_PENDING_NOTE)
    pool = top_k * CANDIDATES_PER_RESULT if method == "hybrid" else top_k
    try:
        semantic = semantic_search(
            db,
            store=store,
            embedder=embedder,
            repository_id=snapshot.repository_id,
            snapshot_id=snapshot.id,
            query=query,
            top_k=pool,
            min_score=min_score,
        )
    except EmbeddingError as exc:
        logger.warning("Query embedding failed (%s); answering from keyword search", exc)
        keyword = keyword_search(db, keyword_cache, snapshot.repository_id, snapshot.id, query, top_k)
        return Retrieval("keyword", keyword, PROVIDER_DOWN_NOTE)
    if method == "semantic":
        return Retrieval("semantic", semantic)
    keyword = keyword_search(db, keyword_cache, snapshot.repository_id, snapshot.id, query, pool)
    return Retrieval("hybrid", fuse(semantic, keyword, top_k))


def fuse(semantic: list[RetrievedChunk], keyword: list[RetrievedChunk], top_k: int) -> list[RetrievedChunk]:
    """Reciprocal rank fusion of the two ranked lists, keeping each method's top result. A chunk
    keeps its cosine score from vector search (None if only keywords found it) and its matched
    terms from keyword search.

    When vector search found nothing above the relevance threshold, keyword hits count only if
    they match an identifier written as code or at least two different words: otherwise a
    question unrelated to the code ("tell me a joke about Python") would reach the model with
    excerpts that merely share one word with it."""
    if not semantic:
        keyword = [c for c in keyword if _strong(c)]
    scores: dict[uuid.UUID, float] = defaultdict(float)
    chunks: dict[uuid.UUID, RetrievedChunk] = {}
    for ranked in (semantic, keyword):
        for rank, chunk in enumerate(ranked, start=1):
            scores[chunk.chunk_id] += 1.0 / (RRF_K + rank)
            seen = chunks.get(chunk.chunk_id)
            if seen is None:
                chunks[chunk.chunk_id] = chunk
            elif chunk.matched_terms and not seen.matched_terms:
                chunks[chunk.chunk_id] = RetrievedChunk(
                    **{**seen.__dict__, "matched_terms": chunk.matched_terms}
                )
    semantic_rank = {c.chunk_id: i for i, c in enumerate(semantic)}
    order = sorted(scores, key=lambda cid: (-scores[cid], semantic_rank.get(cid, len(semantic))))
    chosen = order[:top_k]
    # Plain RRF lets chunks both methods ranked moderately outscore one method's first result
    # (2/(60+r) > 1/61). A method's best match is strong evidence, so it always keeps a place:
    # it replaces the lowest-ranked fused result that is not itself a protected top result.
    protected = [ranked[0].chunk_id for ranked in (semantic, keyword) if ranked]
    for cid in protected:
        if cid in chosen:
            continue
        replaceable = [i for i in range(len(chosen) - 1, -1, -1) if chosen[i] not in protected]
        if len(chosen) < top_k:
            chosen.append(cid)
        elif replaceable:
            chosen[replaceable[0]] = cid
    chosen.sort(key=order.index)
    return [chunks[cid] for cid in chosen]


def _strong(chunk: RetrievedChunk) -> bool:
    terms = {t.lower() for t in chunk.matched_terms}
    return len(terms) >= 2 or any(_CODE_TERM.search(t) for t in chunk.matched_terms)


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
