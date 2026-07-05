from __future__ import annotations

import ipaddress
import os
from collections.abc import AsyncGenerator
from unittest.mock import AsyncMock

import pytest

from app.core.security import ssrf
from tests.support.env import configure_test_environment

configure_test_environment()


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "unit: fast isolated tests with mocked external dependencies",
    )
    config.addinivalue_line(
        "markers",
        "integration: tests using real database and/or message broker fixtures",
    )
    config.addinivalue_line(
        "markers",
        "e2e: end-to-end pipeline tests across multiple components",
    )


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        path = str(item.fspath)
        if "/tests/integration/" in path:
            item.add_marker(pytest.mark.integration)
        elif "/tests/unit/" in path:
            item.add_marker(pytest.mark.unit)


@pytest.fixture(autouse=True)
async def reset_http_client() -> AsyncGenerator[None, None]:
    from app.infrastructure.http_client import close_http_client

    yield
    await close_http_client()


@pytest.fixture(autouse=True)
def reset_portfolio_flags() -> None:
    import os

    from app.core.config import get_settings

    yield
    os.environ["PORTFOLIO_EXTENSIONS_ENABLED"] = "false"
    os.environ["WEBHOOK_OUTBOX_ENABLED"] = "false"
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def stub_webhook_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    original = ssrf._resolve_host_ips

    def fake_resolve(hostname: str) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
        if hostname.endswith("example.com"):
            return [ipaddress.ip_address("93.184.216.34")]
        return original(hostname)

    monkeypatch.setattr(ssrf, "_resolve_host_ips", fake_resolve)


@pytest.fixture
def api_headers() -> dict[str, str]:
    return {
        "X-API-Key": os.environ["API_KEY"],
        "X-Idempotency-Key": "idem-test-key-001",
    }


@pytest.fixture
def ops_headers() -> dict[str, str]:
    return {"X-Ops-Key": os.environ["OPS_API_KEY"]}


@pytest.fixture
def mock_publisher() -> AsyncMock:
    publisher = AsyncMock()
    publisher.ensure_connected = AsyncMock()
    publisher.publish = AsyncMock()
    publisher.publish_to_dlq = AsyncMock()
    return publisher
