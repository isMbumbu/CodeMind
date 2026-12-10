"""What a question is answered from: search results and code-graph excerpts, merged under the
excerpt limit and token budget. Shared by chat and the answer evaluation, so the evaluation
measures exactly what users get."""

import logging
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.analysis.service import graph_index
from app.answering.service import Turn, retrieval_query
from app.core.config import Settings
from app.db.models import Snapshot
from app.embeddings.base import Embedder
from app.ingestion.tokens import get_tokenizer
from app.retrieval.graph_context import GraphContext, graph_context, merge
from app.retrieval.keyword import KeywordIndexCache
from app.retrieval.search import Retrieval, RetrievedChunk, retrieve
from app.vectorstore.qdrant_store import QdrantVectorStore

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AnswerContext:
    retrieval: Retrieval
    graph: GraphContext
    chunks: list[RetrievedChunk]


def code_graph_context(db: Session, snapshot: Snapshot, question: str) -> GraphContext:
    """Definitions the question names, from the code graph. Analysis is an addition to search:
    if it fails, the question is answered from search alone."""
    try:
        return graph_context(db, graph_index(db, snapshot.id), snapshot.id, question)
    except Exception:
        logger.exception("Code graph unavailable for snapshot %s; answering from search only", snapshot.id)
        return GraphContext()


def gather_context(
    db: Session,
    *,
    store: QdrantVectorStore,
    embedder: Embedder,
    keyword_cache: KeywordIndexCache,
    settings: Settings,
    snapshot: Snapshot,
    question: str,
    history: Sequence[Turn] = (),
) -> AnswerContext:
    retrieval = retrieve(
        db,
        store=store,
        embedder=embedder,
        keyword_cache=keyword_cache,
        snapshot=snapshot,
        query=retrieval_query(question, history),
        top_k=settings.retrieval_top_k,
        min_score=settings.min_relevance_score,
        method=settings.retrieval_method,
    )
    graph = code_graph_context(db, snapshot, question)
    chunks = merge(
        graph.chunks,
        retrieval.chunks,
        limit=settings.retrieval_top_k,
        budget=settings.answer_context_tokens,
        count=get_tokenizer(settings.chat_model).count,
    )
    return AnswerContext(retrieval=retrieval, graph=graph, chunks=chunks)
