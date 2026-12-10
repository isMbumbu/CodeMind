"""Deterministic stand-ins for external services. No network access in the test suite."""

import hashlib
import math
import re
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from app.answering.llm import ChatMessage
from app.embeddings.base import EmbeddingError, EmbedPurpose
from app.ingestion.fetch import Checkout, FetchError
from app.ingestion.urls import GitHubRepoRef

FIXTURE_SHA = "0123456789abcdef0123456789abcdef01234567"


class FakeEmbedder:
    """Hashed bag-of-words vectors: texts sharing identifiers get high cosine similarity."""

    model = "fake-embedding"
    dimension = 4096

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.purposes: list[EmbedPurpose] = []
        self.fail = False

    def _vector(self, text: str) -> list[float]:
        vec = [0.0] * self.dimension
        for token in re.findall(r"[a-z0-9]+", text.lower()):
            vec[int(hashlib.md5(token.encode()).hexdigest(), 16) % self.dimension] += 1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    def embed(self, texts: list[str], *, purpose: EmbedPurpose = "document") -> list[list[float]]:
        if self.fail:
            raise EmbeddingError("Embedding provider error: RateLimitError")
        self.calls.append(list(texts))
        self.purposes.append(purpose)
        return [self._vector(t) for t in texts]


class FakeChatModel:
    model = "fake-chat"

    def __init__(self, reply: str = "The answer, citing [src/app/auth.py:1-20].") -> None:
        self.reply = reply
        self.calls: list[list[ChatMessage]] = []

    def complete(self, messages: list[ChatMessage]) -> str:
        self.calls.append(messages)
        return self.reply


class LocalFetcher:
    """Serves a local directory as if it were a fresh clone."""

    def __init__(self, root: Path, *, error: str | None = None, commit_sha: str = FIXTURE_SHA) -> None:
        self.root = root
        self.error = error
        self.commit_sha = commit_sha
        self.requested: list[GitHubRepoRef] = []
        self.tokens: list[str | None] = []

    @contextmanager
    def __call__(self, ref: GitHubRepoRef, token: str | None = None) -> Iterator[Checkout]:
        self.requested.append(ref)
        self.tokens.append(token)
        if self.error:
            raise FetchError(self.error)
        yield Checkout(root=self.root, commit_sha=self.commit_sha)


class RecordingDispatcher:
    def __init__(self, run: Callable[[uuid.UUID], None]) -> None:
        self.run = run
        self.run_inline = True
        self.fail = False
        self.dispatched: list[uuid.UUID] = []

    def dispatch(self, job_id: uuid.UUID) -> None:
        if self.fail:
            raise ConnectionError("broker down")
        self.dispatched.append(job_id)
        if self.run_inline:
            self.run(job_id)
