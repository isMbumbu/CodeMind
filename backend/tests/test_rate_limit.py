import pytest

from app.embeddings.rate_limit import MinuteRateLimiter


def limiter(tpm: int | None, rpm: int | None) -> tuple[MinuteRateLimiter, list[float]]:
    now = [0.0]

    def sleep(seconds: float) -> None:
        now[0] += seconds

    return MinuteRateLimiter(
        tokens_per_minute=tpm, requests_per_minute=rpm, clock=lambda: now[0], sleep=sleep
    ), now


def test_requests_within_quota_do_not_wait() -> None:
    lim, now = limiter(1_000, 10)
    for _ in range(5):
        lim.acquire(100)
    assert now[0] == 0 and lim.waited_seconds == 0


def test_token_quota_waits_for_the_window() -> None:
    lim, now = limiter(1_000, None)
    lim.acquire(600)
    lim.acquire(600)  # does not fit until the first leaves the window
    assert now[0] == pytest.approx(60)


def test_request_quota_waits_for_the_window() -> None:
    lim, now = limiter(None, 2)
    lim.acquire(1)
    lim.acquire(1)
    lim.acquire(1)
    assert now[0] == pytest.approx(60)


def test_oversized_request_is_rejected() -> None:
    lim, _ = limiter(100, None)
    with pytest.raises(ValueError):
        lim.acquire(101)
