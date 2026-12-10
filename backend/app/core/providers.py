"""Construction of external clients. Used by FastAPI dependencies and by the Celery worker;
tests override the FastAPI dependencies or build `IndexingDeps` with fakes instead."""

import logging
from functools import lru_cache

from openai import OpenAI
from qdrant_client import QdrantClient

from app.answering.llm import OpenAIChatModel
from app.core.config import get_settings
from app.core.ratelimit import RateLimiter, RedisRateLimiter
from app.embeddings.openai_embedder import OpenAIEmbedder
from app.github_app.api import GitHubAppApi
from app.github_app.crypto import SecretBox
from app.github_app.service import InstallationTokens
from app.ingestion.tokens import get_tokenizer
from app.retrieval.keyword import KeywordIndexCache
from app.vectorstore.qdrant_store import QdrantVectorStore

logger = logging.getLogger(__name__)


class ConfigurationError(Exception):
    """A required setting (such as an API key) is missing."""


@lru_cache
def _openai_client() -> OpenAI:
    settings = get_settings()
    if settings.openai_base_url:
        # Local OpenAI-compatible servers ignore the key, but the client requires one.
        return OpenAI(
            api_key=settings.openai_api_key or "not-needed",
            base_url=settings.openai_base_url,
            max_retries=4,
            timeout=120,  # local models on CPU can be slow
        )
    if not settings.openai_api_key:
        raise ConfigurationError(
            "OPENAI_API_KEY is not configured (or set OPENAI_BASE_URL for a local model)."
        )
    return OpenAI(api_key=settings.openai_api_key, max_retries=4, timeout=60)


@lru_cache
def _chat_client() -> OpenAI:
    settings = get_settings()
    if not settings.chat_base_url:
        return _openai_client()
    if not settings.chat_api_key:
        raise ConfigurationError("CHAT_API_KEY is not configured for CHAT_BASE_URL.")
    return OpenAI(api_key=settings.chat_api_key, base_url=settings.chat_base_url, max_retries=4, timeout=60)


@lru_cache
def _embedding_client() -> OpenAI:
    settings = get_settings()
    if not settings.embedding_base_url:
        return _openai_client()
    if not settings.embedding_api_key:
        raise ConfigurationError("EMBEDDING_API_KEY is not configured for EMBEDDING_BASE_URL.")
    return OpenAI(
        api_key=settings.embedding_api_key, base_url=settings.embedding_base_url, max_retries=2, timeout=120
    )


def check_model_provider() -> bool:
    """True if every configured model API answers. Listing models is free on the providers we use."""
    try:
        for client in {id(c): c for c in (_embedding_client(), _chat_client())}.values():
            client.with_options(max_retries=0, timeout=5).models.list()
    except Exception:
        logger.exception("Readiness: model provider check failed")
        return False
    return True


@lru_cache
def _qdrant_client() -> QdrantClient:
    settings = get_settings()
    return QdrantClient(url=settings.qdrant_url, api_key=settings.qdrant_api_key, timeout=30)


def get_embedder() -> OpenAIEmbedder:
    settings = get_settings()
    return OpenAIEmbedder(
        _embedding_client(),
        model=settings.embedding_model,
        dimension=settings.vector_size,
        tokenizer=get_tokenizer(settings.embedding_model),
        batch_size=settings.embedding_batch_size,
        document_prefix=settings.embedding_document_prefix,
        query_prefix=settings.embedding_query_prefix,
        max_input_tokens=settings.embedding_max_input_tokens,
        request_dimensions=settings.embedding_request_dimensions,
        tokens_per_minute=settings.embedding_tokens_per_minute,
        requests_per_minute=settings.embedding_requests_per_minute,
    )


def get_chat_model() -> OpenAIChatModel:
    return OpenAIChatModel(_chat_client(), get_settings().chat_model)


def get_vector_store() -> QdrantVectorStore:
    settings = get_settings()
    return QdrantVectorStore(_qdrant_client(), settings.qdrant_collection, settings.vector_size)


@lru_cache
def get_keyword_cache() -> KeywordIndexCache:
    """One per process: keyword indexes are built from a snapshot's chunks on first use."""
    return KeywordIndexCache()


@lru_cache
def get_installation_tokens() -> InstallationTokens | None:
    """Read-only tokens for private repositories, or None when the GitHub App is not enabled."""
    settings = get_settings()
    if not settings.github_app_enabled:
        return None
    return InstallationTokens(GitHubAppApi(), SecretBox(settings.data_encryption_key))


@lru_cache
def get_rate_limiter() -> RateLimiter:
    """Shared by every API process through Redis."""
    return RedisRateLimiter(get_settings().redis_url)
