import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_blank_compose_values_count_as_unset() -> None:
    settings = Settings(_env_file=None, embedding_dimensions="", openai_base_url="")  # type: ignore[arg-type]
    assert settings.embedding_dimensions is None
    assert settings.openai_base_url is None
    assert settings.vector_size == 1536


def test_local_embedding_model_has_a_known_size() -> None:
    settings = Settings(_env_file=None, embedding_model="nomic-embed-text")  # type: ignore[call-arg]
    assert settings.vector_size == 768


def test_unknown_embedding_model_needs_explicit_dimensions() -> None:
    with pytest.raises(ValidationError, match="EMBEDDING_DIMENSIONS"):
        Settings(_env_file=None, embedding_model="mystery-embedder")  # type: ignore[call-arg]
    explicit = Settings(_env_file=None, embedding_model="mystery-embedder", embedding_dimensions=384)  # type: ignore[call-arg]
    assert explicit.vector_size == 384


def test_chat_can_use_a_separate_api() -> None:
    settings = Settings(_env_file=None, chat_base_url="", chat_api_key="")  # type: ignore[call-arg]
    assert settings.chat_base_url is None
    settings = Settings(_env_file=None, chat_base_url="https://api.groq.com/openai/v1")  # type: ignore[call-arg]
    assert settings.chat_base_url == "https://api.groq.com/openai/v1"
