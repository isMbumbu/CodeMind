import logging
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.answering.context import gather_context
from app.answering.llm import ChatModel, LLMError
from app.answering.service import Turn, answer_question
from app.api.deps import get_viewer, rate_limit, readable_repository
from app.api.schemas import ChatRequest, ChatResponse, Citation
from app.auth.service import QuotaExceeded, Viewer, release_question, reserve_question
from app.core.config import Settings, get_settings
from app.core.privacy import PRIVATE_CHAT_REFUSED
from app.core.providers import get_chat_model, get_embedder, get_keyword_cache, get_vector_store
from app.db.models import Repository, Snapshot
from app.db.session import get_db
from app.embeddings.base import Embedder, EmbeddingError
from app.retrieval.keyword import KeywordIndexCache
from app.vectorstore.qdrant_store import QdrantVectorStore

logger = logging.getLogger(__name__)
router = APIRouter(tags=["chat"])


def permalink(repo: Repository, commit_sha: str, path: str, start: int, end: int) -> str | None:
    if not commit_sha:
        return None
    return f"{repo.source_url}/blob/{commit_sha}/{quote(path)}#L{start}-L{end}"


@router.post("/chat", response_model=ChatResponse, dependencies=[Depends(rate_limit("questions"))])
def chat(
    request: ChatRequest,
    db: Session = Depends(get_db),
    store: QdrantVectorStore = Depends(get_vector_store),
    embedder: Embedder = Depends(get_embedder),
    chat_model: ChatModel = Depends(get_chat_model),
    settings: Settings = Depends(get_settings),
    keyword_cache: KeywordIndexCache = Depends(get_keyword_cache),
    viewer: Viewer = Depends(get_viewer),
) -> ChatResponse:
    repo = readable_repository(db, viewer, request.repository_id)
    if repo.private and not settings.chat_is_local:
        # Private code never goes to a hosted model (app/core/privacy.py); checked before any quota.
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, {"code": "private_hosted_model", "message": PRIVATE_CHAT_REFUSED}
        )
    snapshot = db.get(Snapshot, repo.active_snapshot_id) if repo.active_snapshot_id else None
    if snapshot is None:
        # Questions work as soon as a snapshot's files are saved; until then there is nothing to search.
        raise HTTPException(status.HTTP_409_CONFLICT, f"The repository is not ready (status: {repo.status}).")
    # Count the question before spending model quota on it; give it back if answering fails.
    try:
        usage_id = reserve_question(db, viewer, settings)
    except QuotaExceeded as exc:
        code = (
            status.HTTP_401_UNAUTHORIZED
            if exc.code == "login_required"
            else status.HTTP_429_TOO_MANY_REQUESTS
        )
        raise HTTPException(code, {"code": exc.code, "message": exc.message}) from exc
    history = [Turn(t.question, t.answer) for t in request.history]
    # Off-topic messages still count toward the limit: otherwise they would be a free way to use the model.
    try:
        context = gather_context(
            db,
            store=store,
            embedder=embedder,
            keyword_cache=keyword_cache,
            settings=settings,
            snapshot=snapshot,
            question=request.question,
            history=history,
        )
        retrieval, chunks = context.retrieval, context.chunks
        answer = answer_question(request.question, chunks, chat_model, history, context.graph.facts)
    except (EmbeddingError, LLMError) as exc:
        release_question(db, usage_id)
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc
    except Exception:
        release_question(db, usage_id)
        raise
    return ChatResponse(
        answer=answer.text,
        commit_sha=snapshot.commit_sha,
        retrieval=retrieval.mode,
        retrieval_note=retrieval.note,
        scope=answer.scope,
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
