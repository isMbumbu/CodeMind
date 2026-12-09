"""Construction of external clients. Used by FastAPI dependencies and by the Celery worker;
tests override the FastAPI dependencies or build `IndexingDeps` with fakes instead."""

from functools import lru_cache

from openai import OpenAI
from qdrant_client import QdrantClient

from app.answering.llm import OpenAIChatModel
from app.core.config import get_settings
from app.embeddings.openai_embedder import OpenAIEmbedder
from app.ingestion.tokens import get_tokenizer
from app.vectorstore.qdrant_store import QdrantVectorStore


class ConfigurationError(Exception):
    """A required setting (such as an API key) is missing."""


@lru_cache
def _openai_client() -> OpenAI:
    settings = get_settings()
    if not settings.openai_api_key:
        raise ConfigurationError("OPENAI_API_KEY is not configured.")
    return OpenAI(api_key=settings.openai_api_key, max_retries=4, timeout=60)


@lru_cache
def _qdrant_client() -> QdrantClient:
    settings = get_settings()
    return QdrantClient(url=settings.qdrant_url, api_key=settings.qdrant_api_key, timeout=30)


def get_embedder() -> OpenAIEmbedder:
    settings = get_settings()
    return OpenAIEmbedder(
        _openai_client(),
        model=settings.embedding_model,
        dimension=settings.vector_size,
        tokenizer=get_tokenizer(settings.embedding_model),
        batch_size=settings.embedding_batch_size,
    )


def get_chat_model() -> OpenAIChatModel:
    return OpenAIChatModel(_openai_client(), get_settings().chat_model)


def get_vector_store() -> QdrantVectorStore:
    settings = get_settings()
    return QdrantVectorStore(_qdrant_client(), settings.qdrant_collection, settings.vector_size)
