from typing import Protocol


class EmbeddingError(Exception):
    """The embedding provider failed after retries."""


class Embedder(Protocol):
    model: str
    dimension: int

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Embed texts, returning one vector per input in the same order."""
        ...
