from types import SimpleNamespace
from typing import Any

import httpx
import openai
import pytest

from app.embeddings.base import EmbeddingError
from app.embeddings.openai_embedder import MAX_TOKENS_PER_INPUT, OpenAIEmbedder
from app.ingestion.tokens import get_tokenizer


class FakeEmbeddingsAPI:
    def __init__(self, fail: bool = False) -> None:
        self.requests: list[list[str]] = []
        self.fail = fail

    def create(self, *, model: str, input: list[str]) -> Any:
        if self.fail:
            request = httpx.Request("POST", "https://api.openai.com/v1/embeddings")
            raise openai.APIConnectionError(request=request)
        self.requests.append(input)
        # Return items out of order to prove the embedder re-sorts by index.
        data = [SimpleNamespace(index=i, embedding=[float(len(text))]) for i, text in enumerate(input)]
        return SimpleNamespace(data=list(reversed(data)))


def make_embedder(api: FakeEmbeddingsAPI, batch_size: int = 3) -> OpenAIEmbedder:
    client: Any = SimpleNamespace(embeddings=api)
    return OpenAIEmbedder(
        client,
        model="text-embedding-3-small",
        dimension=1,
        tokenizer=get_tokenizer("text-embedding-3-small"),
        batch_size=batch_size,
    )


def test_batches_requests_and_preserves_order() -> None:
    api = FakeEmbeddingsAPI()
    texts = ["a" * n for n in range(1, 8)]
    vectors = make_embedder(api, batch_size=3).embed(texts)
    assert [len(r) for r in api.requests] == [3, 3, 1]
    assert vectors == [[float(len(t))] for t in texts]


def test_truncates_inputs_over_the_model_limit() -> None:
    api = FakeEmbeddingsAPI()
    huge = "token " * (MAX_TOKENS_PER_INPUT + 500)
    make_embedder(api).embed([huge])
    sent = api.requests[0][0]
    assert get_tokenizer("text-embedding-3-small").count(sent) == MAX_TOKENS_PER_INPUT


def test_provider_errors_become_embedding_errors() -> None:
    with pytest.raises(EmbeddingError):
        make_embedder(FakeEmbeddingsAPI(fail=True)).embed(["hello"])


def test_applies_task_prefix_for_each_purpose() -> None:
    api = FakeEmbeddingsAPI()
    client: Any = SimpleNamespace(embeddings=api)
    embedder = OpenAIEmbedder(
        client,
        model="nomic-embed-text",
        dimension=1,
        tokenizer=get_tokenizer("nomic-embed-text"),
        document_prefix="search_document: ",
        query_prefix="search_query: ",
    )
    embedder.embed(["def login(): ..."])
    embedder.embed(["where is login handled?"], purpose="query")
    assert api.requests == [["search_document: def login(): ..."], ["search_query: where is login handled?"]]
