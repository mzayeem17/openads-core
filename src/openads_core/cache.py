"""Local SQLite report cache and per-bucket rate limiter.

SpringServe allows 240 requests/min per account and only 10/min on the reporting endpoint, and
GAM quotas are shared with the UI, so live connectors cache report results and queue calls.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Any


class ReportCache:
    """Key → JSON value with a time-to-live. Thread-safe; ``:memory:`` for tests."""

    def __init__(self, path: Path | str = ":memory:", clock: Callable[[], float] = time.time):
        if isinstance(path, Path):
            path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, value TEXT, expires REAL)"
        )
        self._lock = threading.Lock()
        self._clock = clock

    def get(self, key: str) -> Any | None:
        with self._lock:
            row = self._db.execute(
                "SELECT value, expires FROM cache WHERE key = ?", (key,)
            ).fetchone()
        if row is None:
            return None
        value, expires = row
        if expires < self._clock():
            self.delete(key)
            return None
        return json.loads(value)

    def set(self, key: str, value: Any, ttl_seconds: float) -> None:
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO cache (key, value, expires) VALUES (?, ?, ?)",
                (key, json.dumps(value, default=str), self._clock() + ttl_seconds),
            )
            self._db.commit()

    def delete(self, key: str) -> None:
        with self._lock:
            self._db.execute("DELETE FROM cache WHERE key = ?", (key,))
            self._db.commit()

    def purge_expired(self) -> int:
        with self._lock:
            cur = self._db.execute("DELETE FROM cache WHERE expires < ?", (self._clock(),))
            self._db.commit()
            return cur.rowcount


class RateLimitExceeded(RuntimeError):
    def __init__(self, bucket: str, wait_seconds: float):
        super().__init__(f"rate limit for {bucket!r}: next slot in {wait_seconds:.1f}s")
        self.bucket = bucket
        self.wait_seconds = wait_seconds


class RateLimiter:
    """Sliding-window limiter: at most ``limit`` calls per ``window`` seconds per bucket.

    ``acquire`` waits for a free slot up to ``max_wait`` seconds, then raises.
    """

    def __init__(
        self,
        limits: dict[str, tuple[int, float]],
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._limits = limits
        self._calls: dict[str, deque[float]] = {b: deque() for b in limits}
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()

    def _wait_time(self, bucket: str) -> float:
        limit, window = self._limits[bucket]
        calls = self._calls[bucket]
        now = self._clock()
        while calls and calls[0] <= now - window:
            calls.popleft()
        if len(calls) < limit:
            return 0.0
        return calls[0] + window - now

    def acquire(self, *buckets: str, max_wait: float = 65.0) -> None:
        while True:
            with self._lock:
                wait = max((self._wait_time(b) for b in buckets), default=0.0)
                if wait <= 0:
                    now = self._clock()
                    for b in buckets:
                        self._calls[b].append(now)
                    return
            if wait > max_wait:
                raise RateLimitExceeded(",".join(buckets), wait)
            self._sleep(wait)
            max_wait -= wait


SPRINGSERVE_LIMITS = {"springserve:api": (240, 60.0), "springserve:report": (10, 60.0)}
