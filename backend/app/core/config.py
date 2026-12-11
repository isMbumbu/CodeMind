from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.privacy import DEFAULT_LOCAL_HOSTS, is_local_url

# Output dimensions of the embedding models we support out of the box.
# Any other model must set EMBEDDING_DIMENSIONS explicitly.
KNOWN_EMBEDDING_DIMENSIONS = {
    "text-embedding-3-small": 1536,
    "text-embedding-3-large": 3072,
    "text-embedding-ada-002": 1536,
    "nomic-embed-text": 768,  # local, via Ollama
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

    # Any OpenAI-compatible API. Leave OPENAI_BASE_URL empty for OpenAI itself (key required),
    # or point it at a local server such as Ollama (http://localhost:11434/v1; no key needed).
    openai_api_key: str = ""
    openai_base_url: str | None = None
    embedding_model: str = "text-embedding-3-small"
    embedding_dimensions: int | None = None
    embedding_batch_size: int = Field(default=96, ge=1, le=2048)
    # Optional separate API for embeddings (e.g. Gemini's OpenAI-compatible endpoint). When
    # EMBEDDING_BASE_URL is empty, embeddings use OPENAI_BASE_URL / OPENAI_API_KEY.
    embedding_base_url: str | None = None
    embedding_api_key: str = ""
    # Ask the model for EMBEDDING_DIMENSIONS-sized vectors (models with adjustable output size).
    embedding_request_dimensions: bool = False
    embedding_max_input_tokens: int = Field(default=8_191, ge=256)
    # Free tiers meter tokens and requests per minute; the embedder paces itself under them.
    embedding_tokens_per_minute: int | None = Field(default=None, ge=1_000)
    embedding_requests_per_minute: int | None = Field(default=None, ge=1)
    chat_model: str = "gpt-4o-mini"
    # Optional separate API for chat, e.g. a free hosted model (Groq, Gemini) while embeddings stay
    # local. When CHAT_BASE_URL is empty, chat uses the same API as embeddings.
    chat_base_url: str | None = None
    chat_api_key: str = ""
    # Task prefixes for models trained with them (nomic-embed-text: "search_document: " / "search_query: ").
    embedding_document_prefix: str = ""
    embedding_query_prefix: str = ""

    # Chunking: windows of up to `chunk_lines` lines, never more than `chunk_max_tokens`.
    chunk_lines: int = Field(default=80, ge=5)
    chunk_overlap: int = Field(default=10, ge=0)
    chunk_max_tokens: int = Field(default=1200, ge=100, le=8000)
    # "symbol": analysed files (Python, TypeScript, JavaScript) are cut only between definitions.
    # Off by default: on the CodeMind retrieval set it did not beat windows (docs/evaluation).
    chunking_strategy: Literal["window", "symbol"] = "window"

    # Ingestion limits protect cost and the worker; exceeding one fails the job clearly.
    max_file_bytes: int = Field(default=500_000, ge=1_000)
    max_files: int = Field(default=5_000, ge=1)
    max_chunks: int = Field(default=25_000, ge=1)
    clone_timeout_seconds: int = Field(default=180, ge=10)
    # Fail jobs left running by a dead worker when a worker starts. Correct for one worker
    # service (as in docker-compose); turn off when several workers share the queue.
    recover_jobs_on_worker_start: bool = True
    # Ready snapshots kept per repository, the active one included. Older ones are deleted
    # (rows and vectors) after a successful index.
    snapshots_retained: int = Field(default=2, ge=1, le=20)

    # Identity and quotas. Sign-in is GitHub OAuth; it is on when GITHUB_CLIENT_ID is set. Without
    # it the API runs in local mode: one implicit user, no quotas, every repository manageable.
    github_client_id: str = ""
    github_client_secret: str = ""
    # Secret for hashing visitor IP addresses. Required when sign-in is on.
    session_secret: str = ""
    # Where the browser lands after signing in, and the API's own public URL (OAuth callback).
    frontend_url: str = "http://localhost:3000"
    public_api_url: str = "http://localhost:8000"
    # Set on deployments served over HTTPS so cookies are only sent over TLS (required when
    # PUBLIC_API_URL is https).
    cookie_secure: bool = False
    # "lax" when the frontend and API share a site (localhost, or app.example.com + api.example.com).
    # "none" only if they are on different sites; it needs COOKIE_SECURE, and the API's Origin check
    # then carries the CSRF protection alone.
    cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    # Reverse proxies (addresses or CIDR ranges) whose X-Forwarded-For is believed. Empty: the
    # connection's address is the client's, and X-Forwarded-For is ignored.
    trusted_proxies: list[str] = []
    # Largest request body accepted (bytes).
    max_request_bytes: int = Field(default=256_000, ge=1_000)
    # Interactive API docs (/docs, /redoc, /openapi.json). Default: on locally, off in production.
    expose_docs: bool | None = None
    session_days: int = Field(default=30, ge=1, le=365)
    # Questions an anonymous visitor can ask in total before signing in (demo repositories only).
    anon_free_questions: int = Field(default=1, ge=0)
    # Backstop for visitors who clear cookies: anonymous questions per IP address per day (0: off).
    anon_questions_per_ip_per_day: int = Field(default=10, ge=0)
    # Questions a signed-in user can ask per rolling 24 hours (protects the shared model quota).
    user_daily_questions: int = Field(default=4, ge=1)
    # The owner(s): unlimited questions, exempt from rate limits, manage demo repositories and the
    # GitHub App. ADMIN_GITHUB_IDS (GitHub's permanent numeric user ids) is the safe form: a login can
    # be renamed and then claimed by someone else. When ids are set, logins are ignored.
    admin_github_ids: list[int] = []
    admin_github_logins: list[str] = []

    # Rate limits (on by default when sign-in is on). Per signed-in user, or per IP address for
    # visitors. Admins are exempt. Exceeding one answers 429 with Retry-After.
    rate_limits_enabled: bool | None = None
    rate_limit_requests_per_minute: int = Field(default=300, ge=1)  # every API request
    rate_limit_sign_ins_per_minute: int = Field(default=20, ge=1)  # per IP address
    rate_limit_questions_per_minute: int = Field(default=10, ge=1)
    rate_limit_indexing_per_hour: int = Field(default=20, ge=1)  # adding and re-indexing
    rate_limit_change_reports_per_hour: int = Field(default=30, ge=1)
    max_repositories_per_user: int = Field(default=25, ge=1)

    # Change analysis reads pull requests and files from GitHub. Without a token GitHub allows 60 API
    # requests an hour per IP address; a token with no scopes raises that to 5,000. Never commit it.
    github_token: str = ""
    # Encrypts the GitHub App's stored secrets (random, at least 32 characters). Set it to enable
    # the GitHub App (private and organization repositories); changing it means registering again.
    data_encryption_key: str = ""

    # Private repositories' code is only sent to model servers on these hosts (see app/core/privacy).
    local_model_hosts: list[str] = list(DEFAULT_LOCAL_HOSTS)
    change_max_files: int = Field(default=300, ge=1, le=1000)

    # Retrieval. MIN_RELEVANCE_SCORE is a floor for vector results, calibrated for nomic-embed-text
    # (docs/evaluation/threshold.md): no value separates off-topic questions from real ones, and up
    # to 0.45 it keeps every labelled relevant chunk. Recalibrate when changing the embedding model.
    retrieval_top_k: int = Field(default=8, ge=1, le=50)
    # hybrid: vector and keyword results fused (default); semantic: vectors only.
    retrieval_method: Literal["hybrid", "semantic"] = "hybrid"
    min_relevance_score: float = Field(default=0.25, ge=0.0, le=1.0)
    # Tokens of repository excerpts per answer. Free chat tiers cap a request's size (Groq's free
    # tier: 8,000 tokens per minute, prompt and answer together), so excerpts stop at this budget.
    answer_context_tokens: int = Field(default=4_500, ge=500)

    @field_validator(
        "embedding_dimensions",
        "openai_base_url",
        "chat_base_url",
        "embedding_base_url",
        "embedding_tokens_per_minute",
        "embedding_requests_per_minute",
        "rate_limits_enabled",
        "expose_docs",
        mode="before",
    )
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        # Docker Compose passes unset variables as empty strings.
        return None if value == "" else value

    @model_validator(mode="after")
    def _check_consistency(self) -> "Settings":
        if self.chunk_overlap >= self.chunk_lines:
            raise ValueError("CHUNK_OVERLAP must be smaller than CHUNK_LINES")
        if self.auth_enabled and (not self.github_client_secret or len(self.session_secret) < 32):
            raise ValueError(
                "GITHUB_CLIENT_ID is set: GITHUB_CLIENT_SECRET and a SESSION_SECRET of at least"
                " 32 characters are required too"
            )
        if self.cookie_samesite == "none" and not self.cookie_secure:
            raise ValueError("COOKIE_SAMESITE=none requires COOKIE_SECURE=true")
        if self.production:
            problems = []
            if not self.cookie_secure:
                problems.append("COOKIE_SECURE=true")
            if not self.frontend_url.startswith("https://"):
                problems.append("an https FRONTEND_URL")
            if self.auth_enabled and len(self.session_secret) < 32:
                problems.append("a SESSION_SECRET of at least 32 characters")
            if problems:
                raise ValueError("PUBLIC_API_URL is https (production): set " + ", ".join(problems))
        if self.embedding_dimensions is None and self.embedding_model not in KNOWN_EMBEDDING_DIMENSIONS:
            raise ValueError(
                f"Unknown embedding model {self.embedding_model!r}: set EMBEDDING_DIMENSIONS explicitly"
            )
        return self

    @property
    def auth_enabled(self) -> bool:
        return bool(self.github_client_id)

    @property
    def production(self) -> bool:
        """Served on a public HTTPS address: unsafe settings are refused at start-up."""
        return self.public_api_url.startswith("https://")

    @property
    def docs_enabled(self) -> bool:
        return self.expose_docs if self.expose_docs is not None else not self.production

    @property
    def limits_enabled(self) -> bool:
        return self.rate_limits_enabled if self.rate_limits_enabled is not None else self.auth_enabled

    @property
    def allowed_origins(self) -> list[str]:
        """Sites that may send state-changing requests: the frontend, and the API itself (docs)."""
        return [*self.cors_origins, self.frontend_url, self.public_api_url]

    def is_admin(self, github_id: int, login: str) -> bool:
        if self.admin_github_ids:
            return github_id in self.admin_github_ids
        return login.lower() in {a.lower() for a in self.admin_github_logins}

    @property
    def github_app_enabled(self) -> bool:
        """Private repositories need sign-in (they always have an owner) and encrypted storage."""
        return self.auth_enabled and len(self.data_encryption_key) >= 32

    @property
    def chat_is_local(self) -> bool:
        """Questions are answered by a model on this machine (the chat client's fallbacks)."""
        return is_local_url(self.chat_base_url or self.openai_base_url, self.local_model_hosts)

    @property
    def embeddings_are_local(self) -> bool:
        """Code is embedded by a model on this machine (the embedding client's fallbacks)."""
        return is_local_url(self.embedding_base_url or self.openai_base_url, self.local_model_hosts)

    @property
    def vector_size(self) -> int:
        return self.embedding_dimensions or KNOWN_EMBEDDING_DIMENSIONS[self.embedding_model]


@lru_cache
def get_settings() -> Settings:
    return Settings()
