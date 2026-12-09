import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Chunk
from app.embeddings.base import Embedder
from app.vectorstore.qdrant_store import QdrantVectorStore


@dataclass(frozen=True)
class RetrievedChunk:
    chunk_id: uuid.UUID
    path: str
    language: str
    start_line: int
    end_line: int
    text: str
    score: float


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
    if not hits:
        return []
    ids = [uuid.UUID(h.id) for h in hits]
    rows = db.scalars(
        select(Chunk).where(
            Chunk.repository_id == repository_id, Chunk.snapshot_id == snapshot_id, Chunk.id.in_(ids)
        )
    ).all()
    by_id = {row.id: row for row in rows}
    results = []
    for hit, chunk_id in zip(hits, ids, strict=True):
        chunk = by_id.get(chunk_id)
        if chunk is None:  # vector without a backing row (stale index): never cite it
            continue
        results.append(
            RetrievedChunk(
                chunk_id=chunk.id,
                path=chunk.path,
                language=chunk.language,
                start_line=chunk.start_line,
                end_line=chunk.end_line,
                text=chunk.text,
                score=hit.score,
            )
        )
    return results
