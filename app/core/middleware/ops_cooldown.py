from __future__ import annotations

from app.core.config import get_settings
from app.infrastructure.rate_limit_store import (
    RateLimitStore,
    create_rate_limit_store,
)


class OpsActionCooldown:
    """Enforce per-ops-key cooldown on destructive endpoints (1 action per window)."""

    def __init__(self, store: RateLimitStore) -> None:
        self._store = store

    async def check(self, action: str, ops_key_hash: str, *, cooldown_seconds: float) -> bool:
        key = f"ops-cooldown:{action}:{ops_key_hash}"
        return await self._store.allow(key, limit=1, window_seconds=cooldown_seconds)


_ops_cooldown: OpsActionCooldown | None = None


def get_ops_cooldown_store(redis_url: str) -> OpsActionCooldown:
    global _ops_cooldown
    if _ops_cooldown is None:
        settings = get_settings()
        store = create_rate_limit_store(
            redis_url=redis_url,
            production=settings.is_production,
        )
        _ops_cooldown = OpsActionCooldown(store)
    return _ops_cooldown
