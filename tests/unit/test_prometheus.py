from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.api.routes.prometheus import _format_metric, prometheus_metrics
from app.main import create_app


def test_format_metric_without_labels() -> None:
    assert _format_metric("pending_count", 42) == "payflow_pending_count 42"


def test_format_metric_with_labels() -> None:
    line = _format_metric("queue_depth", 3, {"queue": "payments.new"})
    assert line == 'payflow_queue_depth{queue="payments.new"} 3'


@pytest.mark.asyncio
async def test_prometheus_metrics_endpoint_success(
    monkeypatch: pytest.MonkeyPatch,
    ops_headers: dict[str, str],
) -> None:
    from app.core.config import get_settings

    monkeypatch.setenv("PORTFOLIO_EXTENSIONS_ENABLED", "true")
    get_settings.cache_clear()
    app = create_app()
    mock_session = AsyncMock()
    mock_session.__aenter__ = AsyncMock(return_value=mock_session)
    mock_session.__aexit__ = AsyncMock(return_value=None)

    with (
        patch(
            "app.api.routes.prometheus.async_session_factory",
            return_value=mock_session,
        ),
        patch(
            "app.api.routes.prometheus.MetricsService.collect",
            new=AsyncMock(
                return_value={
                    "pending_payments": 2,
                    "ignored": "not-a-number",
                    "outbox_pending": 1,
                },
            ),
        ),
        patch(
            "app.api.routes.prometheus.RabbitMqOps.get_queue_depths",
            new=AsyncMock(
                return_value={"payments.new": 5, "payments.dlq": 1},
            ),
        ),
    ):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/metrics", headers=ops_headers)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    body = response.text
    assert "payflow_pending_payments 2" in body
    assert 'payflow_queue_depth{queue="payments.new"} 5' in body
    assert "ignored" not in body.split("\n")[0]


@pytest.mark.asyncio
async def test_prometheus_metrics_endpoint_queue_scrape_error(
    monkeypatch: pytest.MonkeyPatch,
    ops_headers: dict[str, str],
) -> None:
    from app.core.config import get_settings

    monkeypatch.setenv("PORTFOLIO_EXTENSIONS_ENABLED", "true")
    get_settings.cache_clear()
    app = create_app()
    mock_session = AsyncMock()
    mock_session.__aenter__ = AsyncMock(return_value=mock_session)
    mock_session.__aexit__ = AsyncMock(return_value=None)

    with (
        patch(
            "app.api.routes.prometheus.async_session_factory",
            return_value=mock_session,
        ),
        patch(
            "app.api.routes.prometheus.MetricsService.collect",
            new=AsyncMock(return_value={"pending_payments": 0}),
        ),
        patch(
            "app.api.routes.prometheus.RabbitMqOps.get_queue_depths",
            new=AsyncMock(side_effect=RuntimeError("broker down")),
        ),
    ):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/metrics", headers=ops_headers)

    assert response.status_code == 200
    assert "payflow_queue_depth_scrape_error 1" in response.text


@pytest.mark.asyncio
async def test_prometheus_metrics_handler_direct() -> None:
    mock_session = AsyncMock()
    mock_session.__aenter__ = AsyncMock(return_value=mock_session)
    mock_session.__aexit__ = AsyncMock(return_value=None)

    with (
        patch(
            "app.api.routes.prometheus.async_session_factory",
            return_value=mock_session,
        ),
        patch(
            "app.api.routes.prometheus.MetricsService",
            return_value=MagicMock(
                collect=AsyncMock(return_value={"metric_a": 1.5}),
            ),
        ),
        patch(
            "app.api.routes.prometheus.RabbitMqOps",
            return_value=MagicMock(get_queue_depths=AsyncMock(return_value={})),
        ),
    ):
        response = await prometheus_metrics()

    assert response.status_code == 200
    assert b"payflow_metric_a 1.5" in response.body
