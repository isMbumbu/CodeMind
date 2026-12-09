from functools import lru_cache

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Output dimensions of the OpenAI embedding models we support out of the box.
# Any other model must set EMBEDDING_DIMENSIONS explicitly.
KNOWN_EMBEDDING_DIMENSIONS = {
    "text-embedding-3-small": 1536,
    "text-embedding-3-large": 3072,
    "text-embedding-ada-002": 1536,
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "CodeMind API"
    log_level: str = "INFO"
    cors_origins: list[str] = ["http://localhost:3000"]

    database_url: str = "postgresql+psycopg://codemind:codemind@localhost:5432/codemind"
    redis_url: str = "redis://localhost:6379/0"
    qdrant_url: str = "http://localhost:6333"
    qdrant_api_key: str | None = None
    qdrant_collection: str = "code_chunks"

    openai_api_key: str = ""
    embedding_model: str = "text-embedding-3-small"
    embedding_dimensions: int | None = None
    embedding_batch_size: int = Field(default=96, ge=1, le=2048)
    chat_model: str = "gpt-4o-mini"

    # Chunking: windows of up to `chunk_lines` lines, never more than `chunk_max_tokens`.
    chunk_lines: int = Field(default=80, ge=5)
    chunk_overlap: int = Field(default=10, ge=0)
    chunk_max_tokens: int = Field(default=1200, ge=100, le=8000)

    # Ingestion limits protect cost and the worker; exceeding one fails the job clearly.
    max_file_bytes: int = Field(default=500_000, ge=1_000)
    max_files: int = Field(default=5_000, ge=1)
    max_chunks: int = Field(default=25_000, ge=1)
    clone_timeout_seconds: int = Field(default=180, ge=10)

    # Retrieval. The threshold is uncalibrated until the retrieval evaluation runs.
    retrieval_top_k: int = Field(default=8, ge=1, le=50)
    min_relevance_score: float = Field(default=0.25, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _check_consistency(self) -> "Settings":
        if self.chunk_overlap >= self.chunk_lines:
            raise ValueError("CHUNK_OVERLAP must be smaller than CHUNK_LINES")
        if self.embedding_dimensions is None and self.embedding_model not in KNOWN_EMBEDDING_DIMENSIONS:
            raise ValueError(
                f"Unknown embedding model {self.embedding_model!r}: set EMBEDDING_DIMENSIONS explicitly"
            )
        return self

    @property
    def vector_size(self) -> int:
        return self.embedding_dimensions or KNOWN_EMBEDDING_DIMENSIONS[self.embedding_model]


@lru_cache
def get_settings() -> Settings:
    return Settings()
