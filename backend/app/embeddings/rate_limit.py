"""Client-side pacing for APIs with per-minute quotas (e.g. free tiers).

Waiting before a request is cheaper and more predictable than hitting the quota, getting a 429
and backing off: indexing time becomes a known function of the quota instead of a retry storm.
"""

import time
from collections import deque
from collections.abc import Callable

WINDOW_SECONDS = 60.0


class MinuteRateLimiter:
    """Sliding one-minute window over requests and tokens. A limit of None is unlimited."""

    def __init__(
        self,
        *,
        tokens_per_minute: int | None,
        requests_per_minute: int | None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.tokens_per_minute = tokens_per_minute
        self.requests_per_minute = requests_per_minute
        self._clock = clock
        self._sleep = sleep
        self._sent: deque[tuple[float, int]] = deque()
        self.waited_seconds = 0.0

    def pause(self, seconds: float) -> None:
        """Wait because the provider said so (a 429), even if our own count thought there was room."""
        self.waited_seconds += seconds
        self._sleep(seconds)

    def acquire(self, tokens: int) -> None:
        """Block until a request of `tokens` fits in the window, then record it."""
        if self.tokens_per_minute is not None and tokens > self.tokens_per_minute:
            raise ValueError("A single request exceeds the per-minute token limit; use smaller batches.")
        while True:
            now = self._clock()
            while self._sent and now - self._sent[0][0] >= WINDOW_SECONDS:
                self._sent.popleft()
            used_tokens = sum(t for _, t in self._sent)
            fits_requests = self.requests_per_minute is None or len(self._sent) < self.requests_per_minute
            fits_tokens = self.tokens_per_minute is None or used_tokens + tokens <= self.tokens_per_minute
            if fits_requests and fits_tokens:
                self._sent.append((now, tokens))
                return
            # Wait until the oldest request leaves the window, then re-check.
            delay = max(WINDOW_SECONDS - (now - self._sent[0][0]), 0.05)
            self.waited_seconds += delay
            self._sleep(delay)
