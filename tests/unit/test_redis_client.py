import sys
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import app.infrastructure.redis_client as redis_client_module
from app.core.config import get_settings
from app.infrastructure.redis_client import (
    check_redis,
    close_redis_client,
    get_redis_client,
    init_redis_for_app,
    verify_redis_connection,
)


@pytest.fixture(autouse=True)
def _reset_redis_client() -> None:
    redis_client_module._redis_client = None
    get_settings.cache_clear()
    yield
    redis_client_module._redis_client = None
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_get_redis_client_creates_singleton(monkeypatch: pytest.MonkeyPatch) -> None:
    redis_client_module._redis_client = None
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    get_settings.cache_clear()

    mock_redis = MagicMock()
    mock_redis_module = MagicMock()
    mock_redis_module.Redis.from_url = MagicMock(return_value=mock_redis)
    with patch.dict(sys.modules, {"redis": MagicMock(), "redis.asyncio": mock_redis_module}):
        first = await get_redis_client()
        second = await get_redis_client()

    assert first is second is mock_redis
    mock_redis_module.Redis.from_url.assert_called_once()


@pytest.mark.asyncio
async def test_verify_redis_connection_success() -> None:
    mock_client = AsyncMock()
    mock_client.ping = AsyncMock(return_value=True)
    with patch(
        "app.infrastructure.redis_client.get_redis_client",
        new=AsyncMock(return_value=mock_client),
    ):
        await verify_redis_connection()


@pytest.mark.asyncio
async def test_verify_redis_connection_ping_failure() -> None:
    mock_client = AsyncMock()
    mock_client.ping = AsyncMock(return_value=False)
    with (
        patch(
            "app.infrastructure.redis_client.get_redis_client",
            new=AsyncMock(return_value=mock_client),
        ),
        pytest.raises(RuntimeError, match="Redis ping failed"),
    ):
        await verify_redis_connection()


@pytest.mark.asyncio
async def test_close_redis_client() -> None:
    mock_client = AsyncMock()
    redis_client_module._redis_client = mock_client
    await close_redis_client()
    mock_client.aclose.assert_awaited_once()
    assert redis_client_module._redis_client is None


@pytest.mark.asyncio
async def test_check_redis_without_url_non_production(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("REDIS_URL", "")
    get_settings.cache_clear()
    assert await check_redis() is True


@pytest.mark.asyncio
async def test_check_redis_without_url_production(monkeypatch: pytest.MonkeyPatch) -> None:
    mock_settings = MagicMock()
    mock_settings.REDIS_URL = ""
    mock_settings.is_production = True
    with patch("app.infrastructure.redis_client.get_settings", return_value=mock_settings):
        assert await check_redis() is False


@pytest.mark.asyncio
async def test_check_redis_ping_success(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    get_settings.cache_clear()
    mock_client = AsyncMock()
    mock_client.ping = AsyncMock(return_value=True)
    with patch(
        "app.infrastructure.redis_client.get_redis_client",
        new=AsyncMock(return_value=mock_client),
    ):
        assert await check_redis() is True


@pytest.mark.asyncio
async def test_check_redis_ping_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    get_settings.cache_clear()
    with patch(
        "app.infrastructure.redis_client.get_redis_client",
        new=AsyncMock(side_effect=RuntimeError("down")),
    ):
        assert await check_redis() is False


@pytest.mark.asyncio
async def test_init_redis_for_app_skips_without_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REDIS_URL", "")
    get_settings.cache_clear()
    await init_redis_for_app()


@pytest.mark.asyncio
async def test_init_redis_for_app_verifies_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    get_settings.cache_clear()
    with patch(
        "app.infrastructure.redis_client.verify_redis_connection",
        new=AsyncMock(),
    ) as verify:
        await init_redis_for_app()
    verify.assert_awaited_once()
