from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.infrastructure.rate_limit_store import (
    MemoryRateLimitStore,
    RedisRateLimitStore,
    ResilientRateLimitStore,
    create_rate_limit_store,
)


@pytest.mark.asyncio
async def test_memory_rate_limit_store_blocks_at_limit() -> None:
    store = MemoryRateLimitStore()
    assert await store.allow("user:1", limit=2, window_seconds=60.0)
    assert await store.allow("user:1", limit=2, window_seconds=60.0)
    assert not await store.allow("user:1", limit=2, window_seconds=60.0)


@pytest.mark.asyncio
async def test_memory_rate_limit_store_reset_clears_counters() -> None:
    store = MemoryRateLimitStore()
    await store.allow("user:1", limit=1, window_seconds=60.0)
    assert not await store.allow("user:1", limit=1, window_seconds=60.0)
    await store.reset()
    assert await store.allow("user:1", limit=1, window_seconds=60.0)


@pytest.mark.asyncio
async def test_redis_rate_limit_store_allows_under_limit() -> None:
    store = RedisRateLimitStore()
    mock_pipe = MagicMock()
    mock_pipe.zremrangebyscore = MagicMock(return_value=mock_pipe)
    mock_pipe.zadd = MagicMock(return_value=mock_pipe)
    mock_pipe.zcard = MagicMock(return_value=mock_pipe)
    mock_pipe.expire = MagicMock(return_value=mock_pipe)
    mock_pipe.execute = AsyncMock(return_value=[0, True, 1, True])

    mock_client = MagicMock()
    mock_client.pipeline.return_value = mock_pipe
    mock_client.zrem = AsyncMock()

    with patch(
        "app.infrastructure.rate_limit_store.get_redis_client",
        new=AsyncMock(return_value=mock_client),
    ):
        allowed = await store.allow("POST:/payments:key:abc", limit=10, window_seconds=60.0)

    assert allowed is True
    mock_client.zrem.assert_not_awaited()


@pytest.mark.asyncio
async def test_redis_rate_limit_store_rejects_over_limit() -> None:
    store = RedisRateLimitStore()
    mock_pipe = MagicMock()
    mock_pipe.zremrangebyscore = MagicMock(return_value=mock_pipe)
    mock_pipe.zadd = MagicMock(return_value=mock_pipe)
    mock_pipe.zcard = MagicMock(return_value=mock_pipe)
    mock_pipe.expire = MagicMock(return_value=mock_pipe)
    mock_pipe.execute = AsyncMock(return_value=[0, True, 11, True])

    mock_client = MagicMock()
    mock_client.pipeline.return_value = mock_pipe
    mock_client.zrem = AsyncMock()

    with patch(
        "app.infrastructure.rate_limit_store.get_redis_client",
        new=AsyncMock(return_value=mock_client),
    ):
        allowed = await store.allow("POST:/payments:key:abc", limit=10, window_seconds=60.0)

    assert allowed is False
    mock_client.zrem.assert_awaited_once()


@pytest.mark.asyncio
async def test_redis_rate_limit_store_reset_is_noop() -> None:
    store = RedisRateLimitStore()
    await store.reset()


@pytest.mark.asyncio
async def test_resilient_rate_limit_store_falls_back_on_redis_error() -> None:
    store = ResilientRateLimitStore("redis://localhost:6379/0")
    with patch.object(
        store._primary,
        "allow",
        new=AsyncMock(side_effect=RuntimeError("redis down")),
    ):
        assert await store.allow("key", limit=5, window_seconds=10.0)
        assert await store.allow("key", limit=5, window_seconds=10.0)


@pytest.mark.asyncio
async def test_resilient_rate_limit_store_reset_clears_fallback() -> None:
    store = ResilientRateLimitStore("redis://localhost:6379/0")
    with patch.object(store._primary, "allow", new=AsyncMock(side_effect=RuntimeError("down"))):
        await store.allow("key", limit=1, window_seconds=10.0)
        assert not await store.allow("key", limit=1, window_seconds=10.0)
    await store.reset()
    with patch.object(store._primary, "allow", new=AsyncMock(side_effect=RuntimeError("down"))):
        assert await store.allow("key", limit=1, window_seconds=10.0)


def test_create_rate_limit_store_production_requires_redis() -> None:
    with pytest.raises(ValueError, match="REDIS_URL"):
        create_rate_limit_store(redis_url="", production=True)


def test_create_rate_limit_store_non_production_memory_without_redis() -> None:
    store = create_rate_limit_store(redis_url="", production=False)
    assert isinstance(store, MemoryRateLimitStore)


def test_create_rate_limit_store_non_production_resilient_with_redis() -> None:
    store = create_rate_limit_store(redis_url="redis://localhost:6379/0", production=False)
    assert isinstance(store, ResilientRateLimitStore)


def test_create_rate_limit_store_production_uses_redis() -> None:
    store = create_rate_limit_store(redis_url="redis://localhost:6379/0", production=True)
    assert isinstance(store, RedisRateLimitStore)


def test_resilient_rate_limit_store_requires_redis_url() -> None:
    with pytest.raises(ValueError, match="redis_url"):
        ResilientRateLimitStore("")
