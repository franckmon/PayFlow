from __future__ import annotations

import time
from collections import defaultdict

from app.infrastructure.redis_client import get_redis_client

_RECORD_FAILURE_SCRIPT = """
local failures_key = KEYS[1]
local block_key = KEYS[2]
local max_failures = tonumber(ARGV[1])
local block_seconds = tonumber(ARGV[2])

if redis.call('EXISTS', block_key) == 1 then
  return {1, redis.call('TTL', block_key)}
end

local count = redis.call('INCR', failures_key)
if count == 1 then
  redis.call('EXPIRE', failures_key, block_seconds)
end

if count >= max_failures then
  redis.call('SET', block_key, '1', 'EX', block_seconds)
  redis.call('DEL', failures_key)
  return {1, block_seconds}
end

return {0, 0}
"""


class MemoryBruteForceGuard:
    """In-memory brute-force guard for tests and non-production."""

    def __init__(
        self,
        *,
        max_failures: int = 5,
        block_seconds: float = 300.0,
    ) -> None:
        self._max_failures = max_failures
        self._block_seconds = block_seconds
        self._failures: dict[str, list[float]] = defaultdict(list)
        self._blocked_until: dict[str, float] = {}

    async def is_blocked(self, client_ip: str) -> bool:
        now = time.monotonic()
        blocked_until = self._blocked_until.get(client_ip)
        if blocked_until is None:
            return False
        if now >= blocked_until:
            self._blocked_until.pop(client_ip, None)
            self._failures.pop(client_ip, None)
            return False
        return True

    async def block_remaining_seconds(self, client_ip: str) -> float:
        now = time.monotonic()
        blocked_until = self._blocked_until.get(client_ip)
        if blocked_until is None:
            return 0.0
        return max(0.0, blocked_until - now)

    async def record_auth_failure(self, client_ip: str) -> bool:
        now = time.monotonic()
        failures = self._failures[client_ip]
        failures.append(now)
        failures[:] = failures[-self._max_failures :]
        if len(failures) < self._max_failures:
            return False
        self._blocked_until[client_ip] = now + self._block_seconds
        self._failures.pop(client_ip, None)
        return True


class RedisBruteForceGuard:
    """Redis-backed brute-force guard using INCR/EXPIRE and block keys."""

    def __init__(
        self,
        *,
        max_failures: int = 5,
        block_seconds: float = 300.0,
    ) -> None:
        self._max_failures = max_failures
        self._block_seconds = int(block_seconds)
        self._script: object | None = None

    async def _get_script(self):
        if self._script is None:
            client = await get_redis_client()
            self._script = client.register_script(_RECORD_FAILURE_SCRIPT)
        return self._script

    def _block_key(self, client_ip: str) -> str:
        return f"payflow:bf:block:{client_ip}"

    def _failures_key(self, client_ip: str) -> str:
        return f"payflow:bf:failures:{client_ip}"

    async def is_blocked(self, client_ip: str) -> bool:
        client = await get_redis_client()
        ttl = await client.ttl(self._block_key(client_ip))
        return ttl is not None and ttl > 0

    async def block_remaining_seconds(self, client_ip: str) -> float:
        client = await get_redis_client()
        ttl = await client.ttl(self._block_key(client_ip))
        if ttl is None or ttl < 0:
            return 0.0
        return float(ttl)

    async def record_auth_failure(self, client_ip: str) -> bool:
        script = await self._get_script()
        blocked, _ttl = await script(
            keys=[self._failures_key(client_ip), self._block_key(client_ip)],
            args=[self._max_failures, self._block_seconds],
        )
        return int(blocked) == 1


def create_brute_force_guard(
    *,
    redis_url: str,
    production: bool,
    max_failures: int = 5,
    block_seconds: float = 300.0,
) -> MemoryBruteForceGuard | RedisBruteForceGuard:
    if production:
        if not redis_url.strip():
            raise ValueError("REDIS_URL is required in production")
        return RedisBruteForceGuard(max_failures=max_failures, block_seconds=block_seconds)
    if redis_url.strip():
        return RedisBruteForceGuard(max_failures=max_failures, block_seconds=block_seconds)
    return MemoryBruteForceGuard(max_failures=max_failures, block_seconds=block_seconds)


# Backward-compatible alias for unit tests.
BruteForceGuard = MemoryBruteForceGuard
