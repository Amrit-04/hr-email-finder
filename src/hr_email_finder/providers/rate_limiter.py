"""Async rate limiter for outbound API and website requests."""

from __future__ import annotations

import asyncio
import time


class AsyncRateLimiter:
    """Minimum-interval async rate limiter keyed by bucket name."""

    def __init__(self, requests_per_second: float = 2.0) -> None:
        self._min_interval = 1.0 / max(requests_per_second, 0.1)
        self._last_call: dict[str, float] = {}
        self._lock = asyncio.Lock()

    async def acquire(self, bucket: str = "default") -> None:
        async with self._lock:
            now = time.monotonic()
            last = self._last_call.get(bucket, 0.0)
            wait_for = self._min_interval - (now - last)
            if wait_for > 0:
                await asyncio.sleep(wait_for)
            self._last_call[bucket] = time.monotonic()
