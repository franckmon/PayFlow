from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.infrastructure.brute_force_store import (
    MemoryBruteForceGuard,
    RedisBruteForceGuard,
    create_brute_force_guard,
)


@pytest.mark.asyncio
async def test_memory_brute_force_blocks_after_max_failures() -> None:
    guard = MemoryBruteForceGuard(max_failures=2, block_seconds=30.0)
    assert not await guard.is_blocked("1.2.3.4")
    assert not await guard.record_auth_failure("1.2.3.4")
    assert await guard.record_auth_failure("1.2.3.4")
    assert await guard.is_blocked("1.2.3.4")


@pytest.mark.asyncio
async def test_redis_brute_force_uses_lua_script() -> None:
    guard = RedisBruteForceGuard(max_failures=3, block_seconds=60.0)
    mock_script = AsyncMock(return_value=[1, 60])
    mock_client = MagicMock()
    mock_client.register_script.return_value = mock_script

    with patch(
        "app.infrastructure.brute_force_store.get_redis_client",
        new=AsyncMock(return_value=mock_client),
    ):
        blocked = await guard.record_auth_failure("10.0.0.1")

    assert blocked is True
    mock_client.register_script.assert_called_once()
    mock_script.assert_awaited_once()
    keys = mock_script.await_args.kwargs["keys"]
    assert keys[0] == "payflow:bf:failures:10.0.0.1"
    assert keys[1] == "payflow:bf:block:10.0.0.1"


def test_create_brute_force_guard_production_requires_redis() -> None:
    with pytest.raises(ValueError, match="REDIS_URL"):
        create_brute_force_guard(redis_url="", production=True)


def test_create_brute_force_guard_non_production_uses_memory_without_redis() -> None:
    guard = create_brute_force_guard(redis_url="", production=False)
    assert isinstance(guard, MemoryBruteForceGuard)
