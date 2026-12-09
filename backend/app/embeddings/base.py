from typing import Literal, Protocol

# Some embedding models (e.g. nomic-embed-text) are trained with different prefixes for
# stored documents and for search queries, so callers say which one they are embedding.
EmbedPurpose = Literal["document", "query"]


class EmbeddingError(Exception):
    """The embedding provider failed after retries."""


class Embedder(Protocol):
    model: str
    dimension: int

    def embed(self, texts: list[str], *, purpose: EmbedPurpose = "document") -> list[list[float]]:
        """Embed texts, returning one vector per input in the same order."""
        ...
