import logging
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.answering.llm import ChatModel, LLMError
from app.answering.service import answer_question
from app.api.schemas import ChatRequest, ChatResponse, Citation
from app.core.config import Settings, get_settings
from app.core.providers import get_chat_model, get_embedder, get_keyword_cache, get_vector_store
from app.db.models import Repository, Snapshot
from app.db.session import get_db
from app.embeddings.base import Embedder, EmbeddingError
from app.retrieval.keyword import KeywordIndexCache
from app.retrieval.search import retrieve
from app.vectorstore.qdrant_store import QdrantVectorStore

logger = logging.getLogger(__name__)
router = APIRouter(tags=["chat"])


def permalink(repo: Repository, commit_sha: str, path: str, start: int, end: int) -> str | None:
    if not commit_sha:
        return None
    return f"{repo.source_url}/blob/{commit_sha}/{quote(path)}#L{start}-L{end}"


@router.post("/chat", response_model=ChatResponse)
def chat(
    request: ChatRequest,
    db: Session = Depends(get_db),
    store: QdrantVectorStore = Depends(get_vector_store),
    embedder: Embedder = Depends(get_embedder),
    chat_model: ChatModel = Depends(get_chat_model),
    settings: Settings = Depends(get_settings),
    keyword_cache: KeywordIndexCache = Depends(get_keyword_cache),
) -> ChatResponse:
    repo = db.get(Repository, request.repository_id)
    if repo is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Repository not found.")
    snapshot = db.get(Snapshot, repo.active_snapshot_id) if repo.active_snapshot_id else None
    if snapshot is None:
        # Questions work as soon as a snapshot's files are saved; until then there is nothing to search.
        raise HTTPException(status.HTTP_409_CONFLICT, f"The repository is not ready (status: {repo.status}).")
    try:
        retrieval = retrieve(
            db,
            store=store,
            embedder=embedder,
            keyword_cache=keyword_cache,
            snapshot=snapshot,
            query=request.question,
            top_k=settings.retrieval_top_k,
            min_score=settings.min_relevance_score,
        )
        answer = answer_question(request.question, retrieval.chunks, chat_model)
    except (EmbeddingError, LLMError) as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc
    return ChatResponse(
        answer=answer.text,
        commit_sha=snapshot.commit_sha,
        retrieval=retrieval.mode,
        retrieval_note=retrieval.note,
        citations=[
            Citation(
                path=c.path,
                start_line=c.start_line,
                end_line=c.end_line,
                score=None if c.score is None else round(c.score, 4),
                matched_terms=list(c.matched_terms),
                snippet=c.text,
                url=permalink(repo, snapshot.commit_sha, c.path, c.start_line, c.end_line),
            )
            for c in answer.sources
        ],
    )
