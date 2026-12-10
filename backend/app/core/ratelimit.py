"""Rate limits and per-user locks, shared by every API process through Redis.

Fixed windows (INCR + EXPIRE): simple, cheap, and at most twice the limit across a window boundary,
which is enough to protect costs and capacity. If Redis is unreachable, limits are not enforced
(and the failure is logged): sign-in, quotas and access control never depend on Redis.
"""

import contextlib
import logging
import math
import threading
import time
from dataclasses import dataclass
from typing import Protocol

import redis

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Limit:
    name: str  # e.g. "questions"
    count: int
    window_seconds: int


class RateLimited(Exception):
    def __init__(self, limit: Limit, retry_after: int) -> None:
        super().__init__(limit.name)
        self.limit = limit
        self.retry_after = max(1, retry_after)


class LockBusy(Exception):
    pass


class RateLimiter(Protocol):
    def hit(self, limit: Limit, subject: str) -> None:
        """Count one use by `subject`; raise RateLimited if over the limit."""

    def acquire(self, name: str, subject: str, ttl_seconds: int) -> bool:
        """Take an exclusive lock (expires after `ttl_seconds`); False if someone holds it."""

    def release(self, name: str, subject: str) -> None: ...


def _window(limit: Limit, now: float) -> tuple[int, int]:
    start = int(now // limit.window_seconds) * limit.window_seconds
    return start, start + limit.window_seconds


class RedisRateLimiter:
    def __init__(self, url: str) -> None:
        self._redis = redis.Redis.from_url(url, socket_timeout=0.5, socket_connect_timeout=0.5)

    def hit(self, limit: Limit, subject: str) -> None:
        now = time.time()
        start, end = _window(limit, now)
        key = f"rl:{limit.name}:{subject}:{start}"
        try:
            pipe = self._redis.pipeline()
            pipe.incr(key)
            pipe.expire(key, limit.window_seconds + 5)
            used = int(pipe.execute()[0])
        except redis.RedisError as exc:
            logger.warning("Rate limit %s not enforced (Redis unavailable: %s)", limit.name, exc)
            return
        if used > limit.count:
            raise RateLimited(limit, math.ceil(end - now))

    def acquire(self, name: str, subject: str, ttl_seconds: int) -> bool:
        try:
            return bool(self._redis.set(f"lock:{name}:{subject}", "1", nx=True, ex=ttl_seconds))
        except redis.RedisError as exc:
            logger.warning("Lock %s not enforced (Redis unavailable: %s)", name, exc)
            return True

    def release(self, name: str, subject: str) -> None:
        with contextlib.suppress(redis.RedisError):  # it expires on its own
            self._redis.delete(f"lock:{name}:{subject}")


class MemoryRateLimiter:
    """One process only: tests, and local mode without Redis."""

    def __init__(self) -> None:
        self._counts: dict[str, int] = {}
        self._locks: dict[str, float] = {}
        self._mutex = threading.Lock()
        self.now = time.time

    def hit(self, limit: Limit, subject: str) -> None:
        now = self.now()
        start, end = _window(limit, now)
        key = f"{limit.name}:{subject}:{start}"
        with self._mutex:
            self._counts[key] = self._counts.get(key, 0) + 1
            used = self._counts[key]
        if used > limit.count:
            raise RateLimited(limit, math.ceil(end - now))

    def acquire(self, name: str, subject: str, ttl_seconds: int) -> bool:
        key, now = f"{name}:{subject}", self.now()
        with self._mutex:
            if self._locks.get(key, 0) > now:
                return False
            self._locks[key] = now + ttl_seconds
            return True

    def release(self, name: str, subject: str) -> None:
        with self._mutex:
            self._locks.pop(f"{name}:{subject}", None)
