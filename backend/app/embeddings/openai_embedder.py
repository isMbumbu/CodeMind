import logging
import re
from collections.abc import Iterator
from typing import Any

import openai
from openai import OpenAI

from app.embeddings.base import EmbeddingError, EmbedPurpose
from app.embeddings.rate_limit import MinuteRateLimiter
from app.ingestion.tokens import Tokenizer

logger = logging.getLogger(__name__)

# Works with OpenAI and any OpenAI-compatible API (Ollama, Gemini's OpenAI endpoint...).
# OpenAI caps a single embeddings request at 300k tokens across all inputs; stay well under it.
MAX_TOKENS_PER_REQUEST = 250_000
# Per-input limit for the text-embedding-3 family; other models set their own.
MAX_TOKENS_PER_INPUT = 8_191
# Token counts come from a tiktoken approximation of the provider's tokenizer, and providers
# count code differently (Gemini counts it noticeably heavier): keep a margin under per-minute
# quotas so the provider's own count does not exceed them.
QUOTA_SAFETY = 0.7
# A request near the whole minute's quota can never be accepted once anything else was sent in
# that minute; spread each minute's budget over several smaller requests instead.
REQUESTS_PER_BUDGET = 4
# When the provider still answers 429, wait as long as it asks (bounded) and try again.
RATE_LIMIT_ATTEMPTS = 6
DEFAULT_RETRY_SECONDS = 30.0
MAX_RETRY_SECONDS = 90.0
_RETRY_IN = re.compile(r"retry in ([0-9.]+)\s*s", re.IGNORECASE)
# A daily quota (Gemini free tier: 1,000 embedded texts a day, each input counted) cannot be
# waited out: its 429 still says "retry in 30s", but every retry fails until the day resets.
_DAILY_QUOTA = re.compile(r"per\s*day|PerDay", re.IGNORECASE)
DAILY_QUOTA_MESSAGE = (
    "The embedding provider's daily quota is used up (Gemini's free tier embeds 1,000 chunks a day)."
    " It resets daily, at midnight Pacific time for Gemini; until then this repository is searched"
    " by keyword. Re-index after the reset, or use a key with billing enabled."
)


def retry_delay(exc: Exception) -> float:
    """Seconds the provider asked us to wait, from its message (Gemini: 'Please retry in 44.4s')."""
    match = _RETRY_IN.search(str(exc))
    seconds = float(match.group(1)) if match else DEFAULT_RETRY_SECONDS
    return min(seconds + 1.0, MAX_RETRY_SECONDS)


class OpenAIEmbedder:
    def __init__(
        self,
        client: OpenAI,
        *,
        model: str,
        dimension: int,
        tokenizer: Tokenizer,
        batch_size: int = 96,
        document_prefix: str = "",
        query_prefix: str = "",
        max_input_tokens: int = MAX_TOKENS_PER_INPUT,
        request_dimensions: bool = False,
        tokens_per_minute: int | None = None,
        requests_per_minute: int | None = None,
    ) -> None:
        self.client = client
        self.model = model
        self.dimension = dimension
        self.tokenizer = tokenizer
        self.batch_size = batch_size
        self.prefixes: dict[EmbedPurpose, str] = {"document": document_prefix, "query": query_prefix}
        self.max_input_tokens = max_input_tokens
        # Models with adjustable output size (text-embedding-3, Gemini) are asked for `dimension`.
        self.request_dimensions = request_dimensions
        budget = int(tokens_per_minute * QUOTA_SAFETY) if tokens_per_minute else None
        self.max_request_tokens = (
            min(MAX_TOKENS_PER_REQUEST, budget // REQUESTS_PER_BUDGET) if budget else MAX_TOKENS_PER_REQUEST
        )
        self.limiter = MinuteRateLimiter(
            tokens_per_minute=budget,
            requests_per_minute=requests_per_minute,
        )

    def _batches(self, texts: list[str]) -> Iterator[tuple[list[str], int]]:
        limit = min(self.max_input_tokens, self.max_request_tokens)
        batch: list[str] = []
        batch_tokens = 0
        for text, tokens in zip(texts, self.tokenizer.count_many(texts), strict=True):
            if tokens > limit:
                text, tokens = self.tokenizer.truncate(text, limit), limit
            if batch and (len(batch) >= self.batch_size or batch_tokens + tokens > self.max_request_tokens):
                yield batch, batch_tokens
                batch, batch_tokens = [], 0
            batch.append(text)
            batch_tokens += tokens
        if batch:
            yield batch, batch_tokens

    def _request(self, batch: list[str], tokens: int, *, wait_on_rate_limit: bool) -> Any:
        # Indexing can wait out a quota; a person asking a question should not: callers fall
        # back to keyword search instead.
        attempts = RATE_LIMIT_ATTEMPTS if wait_on_rate_limit else 1
        for attempt in range(1, attempts + 1):
            self.limiter.acquire(tokens)
            try:
                # The OpenAI client also retries 5xx responses with backoff.
                if self.request_dimensions:
                    return self.client.embeddings.create(
                        model=self.model, input=batch, dimensions=self.dimension
                    )
                return self.client.embeddings.create(model=self.model, input=batch)
            except openai.RateLimitError as exc:
                if _DAILY_QUOTA.search(str(exc)):
                    logger.warning("Embedding provider's daily quota is used up")
                    raise EmbeddingError(DAILY_QUOTA_MESSAGE) from exc
                if attempt == attempts:
                    logger.warning("Embedding quota exceeded (attempt %d of %d)", attempt, attempts)
                    raise EmbeddingError(
                        "Embedding provider rate limit exceeded; try again in a few minutes"
                    ) from exc
                delay = retry_delay(exc)
                logger.warning("Embedding quota reached; waiting %.0fs as the provider asked", delay)
                self.limiter.pause(delay)
            except openai.OpenAIError as exc:
                logger.exception("Embedding request failed (batch of %d)", len(batch))
                raise EmbeddingError(f"Embedding provider error: {type(exc).__name__}") from exc
        raise AssertionError("unreachable")

    def embed(self, texts: list[str], *, purpose: EmbedPurpose = "document") -> list[list[float]]:
        prefix = self.prefixes[purpose]
        if prefix:
            texts = [prefix + text for text in texts]
        vectors: list[list[float]] = []
        for batch, tokens in self._batches(texts):
            response = self._request(batch, tokens, wait_on_rate_limit=purpose == "document")
            # Items carry an `index`; some compatible APIs (Gemini) omit it on some items. The
            # response is in input order either way, so sort only when every index is present.
            data = list(response.data)
            ordered = (
                sorted(data, key=lambda item: item.index)
                if all(isinstance(i.index, int) for i in data)
                else data
            )
            if len(ordered) != len(batch) or any(len(item.embedding) != self.dimension for item in ordered):
                raise EmbeddingError(
                    f"Embedding provider returned vectors of an unexpected size (expected {self.dimension})"
                )
            vectors.extend(item.embedding for item in ordered)
        return vectors
