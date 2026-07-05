from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from app.core.config import get_settings
from app.infrastructure.brute_force_store import MemoryBruteForceGuard
from app.infrastructure.rate_limit_store import MemoryRateLimitStore
from tests.unit.test_settings_production import _production_env


def apply_production_env(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    env = _production_env()
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    return env


def patch_production_runtime_dependencies(monkeypatch: pytest.MonkeyPatch) -> None:
    """Avoid live Redis during production app tests."""
    monkeypatch.setattr(
        "app.core.middleware.rate_limit.create_rate_limit_store",
        lambda **kwargs: MemoryRateLimitStore(),
    )
    monkeypatch.setattr(
        "app.core.middleware.rate_limit.create_brute_force_guard",
        lambda **kwargs: MemoryBruteForceGuard(),
    )
    monkeypatch.setattr("app.infrastructure.redis_client.init_redis_for_app", AsyncMock())
    monkeypatch.setattr("app.infrastructure.redis_client.close_redis_client", AsyncMock())
