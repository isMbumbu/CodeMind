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

    def create(self, *, model: str, input: list[str], **kwargs: Any) -> Any:
        self.kwargs = kwargs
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


def test_requests_dimensions_and_rejects_wrong_sized_vectors() -> None:
    api = FakeEmbeddingsAPI()
    client: Any = SimpleNamespace(embeddings=api)
    embedder = OpenAIEmbedder(
        client,
        model="gemini-embedding-001",
        dimension=1,
        tokenizer=get_tokenizer("x"),
        request_dimensions=True,
    )
    embedder.embed(["a"])
    assert api.kwargs == {"dimensions": 1}
    embedder.dimension = 768  # the fake returns 1-d vectors: a provider ignoring `dimensions`
    with pytest.raises(EmbeddingError, match="unexpected size"):
        embedder.embed(["a"])


def test_paces_requests_under_a_per_minute_token_quota() -> None:
    api = FakeEmbeddingsAPI()
    client: Any = SimpleNamespace(embeddings=api)
    embedder = OpenAIEmbedder(
        client, model="m", dimension=1, tokenizer=get_tokenizer("x"), batch_size=100, tokens_per_minute=1_000
    )
    now = [0.0]
    slept: list[float] = []
    embedder.limiter._clock = lambda: now[0]

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        now[0] += seconds

    embedder.limiter._sleep = sleep
    texts = ["word " * 150] * 10  # ~1 500 tokens: more than one minute's budget (800)
    vectors = embedder.embed(texts)
    assert len(vectors) == 10
    assert all(sum(get_tokenizer("x").count(t) for t in r) <= 800 for r in api.requests)
    assert len(api.requests) > 1 and slept and sum(slept) >= 60


def test_missing_item_indexes_keep_response_order() -> None:
    class NoIndexAPI(FakeEmbeddingsAPI):
        def create(self, *, model: str, input: list[str], **kwargs: Any) -> Any:
            data = [
                SimpleNamespace(index=None if i else 0, embedding=[float(len(t))])
                for i, t in enumerate(input)
            ]
            return SimpleNamespace(data=data)

    texts = ["a", "bbb", "cc"]
    assert make_embedder(NoIndexAPI()).embed(texts) == [[1.0], [3.0], [2.0]]


def test_rate_limit_waits_as_asked_then_succeeds() -> None:
    class QuotaOnceAPI(FakeEmbeddingsAPI):
        calls = 0

        def create(self, *, model: str, input: list[str], **kwargs: Any) -> Any:
            QuotaOnceAPI.calls += 1
            if QuotaOnceAPI.calls == 1:
                response = httpx.Response(429, request=httpx.Request("POST", "http://x"))
                raise openai.RateLimitError(
                    "Quota exceeded. Please retry in 44.4s.", response=response, body=None
                )
            return super().create(model=model, input=input, **kwargs)

    embedder = make_embedder(QuotaOnceAPI())
    slept: list[float] = []
    embedder.limiter._sleep = slept.append
    assert len(embedder.embed(["a", "b"])) == 2
    assert slept == [45.4]


def test_requests_use_a_fraction_of_the_minute_budget() -> None:
    from app.embeddings.openai_embedder import QUOTA_SAFETY, REQUESTS_PER_BUDGET

    client: Any = SimpleNamespace(embeddings=FakeEmbeddingsAPI())
    embedder = OpenAIEmbedder(
        client,
        model="m",
        dimension=1,
        tokenizer=get_tokenizer("m"),
        tokens_per_minute=30_000,
    )
    assert embedder.max_request_tokens == int(30_000 * QUOTA_SAFETY) // REQUESTS_PER_BUDGET


def test_questions_do_not_wait_on_rate_limits() -> None:
    class QuotaAPI(FakeEmbeddingsAPI):
        def create(self, *, model: str, input: list[str], **kwargs: Any) -> Any:
            response = httpx.Response(429, request=httpx.Request("POST", "http://x"))
            raise openai.RateLimitError("Please retry in 44s.", response=response, body=None)

    embedder = make_embedder(QuotaAPI())
    slept: list[float] = []
    embedder.limiter._sleep = slept.append
    with pytest.raises(EmbeddingError):
        embedder.embed(["where is login"], purpose="query")
    assert slept == []


def test_a_daily_quota_fails_at_once_with_a_clear_message() -> None:
    class DailyQuotaAPI(FakeEmbeddingsAPI):
        calls = 0

        def create(self, *, model: str, input: list[str], **kwargs: Any) -> Any:
            DailyQuotaAPI.calls += 1
            response = httpx.Response(429, request=httpx.Request("POST", "http://x"))
            raise openai.RateLimitError(
                "Quota exceeded for metric: generativelanguage.googleapis.com/"
                "embed_content_free_tier_requests, limit: 1000, description: Embed content requests"
                " per day limit. Please retry in 30.5s.",
                response=response,
                body=None,
            )

    embedder = make_embedder(DailyQuotaAPI())
    slept: list[float] = []
    embedder.limiter._sleep = slept.append
    with pytest.raises(EmbeddingError, match="daily quota"):
        embedder.embed(["a"])
    assert DailyQuotaAPI.calls == 1 and slept == []
