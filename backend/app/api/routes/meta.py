"""Non-secret runtime configuration, so the UI can show what it is actually running against."""

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.core.config import Settings, get_settings

router = APIRouter(tags=["meta"])


class MetaOut(BaseModel):
    embedding_model: str
    embedding_dimensions: int
    chat_model: str
    retrieval_top_k: int
    retrieval_method: str
    min_relevance_score: float
    chunk_lines: int
    chunk_overlap: int
    chunk_max_tokens: int


@router.get("/meta", response_model=MetaOut)
def meta(settings: Settings = Depends(get_settings)) -> MetaOut:
    # Model names and retrieval parameters only: never URLs or keys.
    return MetaOut(
        embedding_model=settings.embedding_model,
        embedding_dimensions=settings.vector_size,
        chat_model=settings.chat_model,
        retrieval_top_k=settings.retrieval_top_k,
        retrieval_method=settings.retrieval_method,
        min_relevance_score=settings.min_relevance_score,
        chunk_lines=settings.chunk_lines,
        chunk_overlap=settings.chunk_overlap,
        chunk_max_tokens=settings.chunk_max_tokens,
    )
