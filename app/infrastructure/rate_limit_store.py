from __future__ import annotations

import asyncio
import time
from collections import defaultdict
from typing import Protocol

from app.infrastructure.redis_client import get_redis_client


class RateLimitStore(Protocol):
    async def allow(self, key: str, *, limit: int, window_seconds: float) -> bool: ...

    async def reset(self) -> None: ...


class MemoryRateLimitStore:
    """Process-local sliding window store."""

    def __init__(self) -> None:
        self._events: dict[str, list[float]] = defaultdict(list)
        self._lock = asyncio.Lock()

    async def allow(self, key: str, *, limit: int, window_seconds: float) -> bool:
        now = time.monotonic()
        async with self._lock:
            bucket = self._events[key]
            cutoff = now - window_seconds
            bucket[:] = [stamp for stamp in bucket if stamp > cutoff]
            if len(bucket) >= limit:
                return False
            bucket.append(now)
            return True

    async def reset(self) -> None:
        async with self._lock:
            self._events.clear()


class RedisRateLimitStore:
    """Redis sorted-set sliding window."""

    async def allow(self, key: str, *, limit: int, window_seconds: float) -> bool:
        client = await get_redis_client()
        now = time.time()
        window_start = now - window_seconds
        redis_key = f"payflow:rl:{key}"
        pipe = client.pipeline()
        pipe.zremrangebyscore(redis_key, 0, window_start)
        pipe.zadd(redis_key, {f"{now}": now})
        pipe.zcard(redis_key)
        pipe.expire(redis_key, int(window_seconds) + 1)
        results = await pipe.execute()
        count = int(results[2])
        if count > limit:
            await client.zrem(redis_key, f"{now}")
            return False
        return True

    async def reset(self) -> None:
        return None


class ResilientRateLimitStore:
    """Prefer Redis with in-memory fallback."""

    def __init__(self, redis_url: str) -> None:
        if not redis_url.strip():
            raise ValueError("redis_url is required for ResilientRateLimitStore")
        self._primary = RedisRateLimitStore()
        self._fallback = MemoryRateLimitStore()

    async def allow(self, key: str, *, limit: int, window_seconds: float) -> bool:
        try:
            return await self._primary.allow(key, limit=limit, window_seconds=window_seconds)
        except Exception:
            return await self._fallback.allow(key, limit=limit, window_seconds=window_seconds)

    async def reset(self) -> None:
        await self._fallback.reset()


def create_rate_limit_store(*, redis_url: str, production: bool) -> RateLimitStore:
    if production:
        if not redis_url.strip():
            raise ValueError("REDIS_URL is required in production")
        return RedisRateLimitStore()
    if redis_url.strip():
        return ResilientRateLimitStore(redis_url)
    return MemoryRateLimitStore()


# Backward-compatible alias used by unit tests.
SlidingWindowCounter = MemoryRateLimitStore
