import logging
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.answering.llm import ChatModel, LLMError
from app.answering.service import answer_question
from app.api.schemas import ChatRequest, ChatResponse, Citation
from app.core.config import Settings, get_settings
from app.core.providers import get_chat_model, get_embedder, get_vector_store
from app.db.models import Repository
from app.db.session import get_db
from app.embeddings.base import Embedder, EmbeddingError
from app.retrieval.search import semantic_search
from app.vectorstore.qdrant_store import QdrantVectorStore

logger = logging.getLogger(__name__)
router = APIRouter(tags=["chat"])


def permalink(repo: Repository, path: str, start: int, end: int) -> str | None:
    if not repo.commit_sha:
        return None
    return f"{repo.source_url}/blob/{repo.commit_sha}/{quote(path)}#L{start}-L{end}"


@router.post("/chat", response_model=ChatResponse)
def chat(
    request: ChatRequest,
    db: Session = Depends(get_db),
    store: QdrantVectorStore = Depends(get_vector_store),
    embedder: Embedder = Depends(get_embedder),
    chat_model: ChatModel = Depends(get_chat_model),
    settings: Settings = Depends(get_settings),
) -> ChatResponse:
    repo = db.get(Repository, request.repository_id)
    if repo is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Repository not found.")
    if repo.active_snapshot_id is None:
        raise HTTPException(status.HTTP_409_CONFLICT, f"The repository is not ready (status: {repo.status}).")
    try:
        chunks = semantic_search(
            db,
            store=store,
            embedder=embedder,
            repository_id=repo.id,
            snapshot_id=repo.active_snapshot_id,
            query=request.question,
            top_k=settings.retrieval_top_k,
            min_score=settings.min_relevance_score,
        )
        answer = answer_question(request.question, chunks, chat_model)
    except (EmbeddingError, LLMError) as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc
    return ChatResponse(
        answer=answer.text,
        commit_sha=repo.commit_sha,
        citations=[
            Citation(
                path=c.path,
                start_line=c.start_line,
                end_line=c.end_line,
                score=round(c.score, 4),
                snippet=c.text,
                url=permalink(repo, c.path, c.start_line, c.end_line),
            )
            for c in answer.sources
        ],
    )
