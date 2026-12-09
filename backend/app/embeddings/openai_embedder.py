import logging
from collections.abc import Iterator

import openai
from openai import OpenAI

from app.embeddings.base import EmbeddingError, EmbedPurpose
from app.ingestion.tokens import Tokenizer

logger = logging.getLogger(__name__)

# Works with OpenAI and any OpenAI-compatible server (e.g. Ollama).
# OpenAI caps a single embeddings request at 300k tokens across all inputs; stay well under it.
MAX_TOKENS_PER_REQUEST = 250_000
# Per-input limit for the text-embedding-3 family.
MAX_TOKENS_PER_INPUT = 8_191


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
    ) -> None:
        self.client = client
        self.model = model
        self.dimension = dimension
        self.tokenizer = tokenizer
        self.batch_size = batch_size
        self.prefixes: dict[EmbedPurpose, str] = {"document": document_prefix, "query": query_prefix}

    def _batches(self, texts: list[str]) -> Iterator[list[str]]:
        batch: list[str] = []
        batch_tokens = 0
        for text, tokens in zip(texts, self.tokenizer.count_many(texts), strict=True):
            if tokens > MAX_TOKENS_PER_INPUT:
                text, tokens = self.tokenizer.truncate(text, MAX_TOKENS_PER_INPUT), MAX_TOKENS_PER_INPUT
            if batch and (len(batch) >= self.batch_size or batch_tokens + tokens > MAX_TOKENS_PER_REQUEST):
                yield batch
                batch, batch_tokens = [], 0
            batch.append(text)
            batch_tokens += tokens
        if batch:
            yield batch

    def embed(self, texts: list[str], *, purpose: EmbedPurpose = "document") -> list[list[float]]:
        prefix = self.prefixes[purpose]
        if prefix:
            texts = [prefix + text for text in texts]
        vectors: list[list[float]] = []
        for batch in self._batches(texts):
            try:
                # The OpenAI client retries rate limits and 5xx responses with backoff.
                response = self.client.embeddings.create(model=self.model, input=batch)
            except openai.OpenAIError as exc:
                logger.exception("Embedding request failed (batch of %d)", len(batch))
                raise EmbeddingError(f"Embedding provider error: {type(exc).__name__}") from exc
            ordered = sorted(response.data, key=lambda item: item.index)
            vectors.extend(item.embedding for item in ordered)
        return vectors
