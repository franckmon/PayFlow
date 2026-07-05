from __future__ import annotations

from typing import TYPE_CHECKING

from app.core.config import get_settings
from app.core.logger import logger
from app.core.logging.context import build_log_extra

if TYPE_CHECKING:
    from redis.asyncio import Redis

_redis_client: Redis | None = None


async def get_redis_client() -> Redis:
    """Return a shared Redis asyncio client, creating it on first use."""
    global _redis_client
    if _redis_client is not None:
        return _redis_client

    from redis.asyncio import Redis

    settings = get_settings()
    _redis_client = Redis.from_url(settings.REDIS_URL, decode_responses=True)
    return _redis_client


async def verify_redis_connection() -> None:
    """Ping Redis; raise on failure."""
    client = await get_redis_client()
    if not await client.ping():
        raise RuntimeError("Redis ping failed")


async def close_redis_client() -> None:
    global _redis_client
    if _redis_client is not None:
        await _redis_client.aclose()
        _redis_client = None


async def check_redis() -> bool:
    settings = get_settings()
    if not settings.REDIS_URL.strip():
        return not settings.is_production
    try:
        client = await get_redis_client()
        return bool(await client.ping())
    except Exception:
        return False


async def init_redis_for_app() -> None:
    """Verify connectivity on startup when Redis is required."""
    settings = get_settings()
    if not settings.REDIS_URL.strip():
        return
    await verify_redis_connection()
    logger.info(
        "redis_connected",
        extra=build_log_extra(event_type="redis.connected"),
    )
