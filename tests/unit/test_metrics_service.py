from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.metrics_service import MetricsService


@pytest.mark.asyncio
async def test_metrics_service_collect_aggregates_all_sources() -> None:
    session = MagicMock()
    service = MetricsService(session, stale_pending_seconds=300.0)

    with (
        patch.object(
            service._payment_repo,
            "get_pending_metrics",
            new=AsyncMock(return_value={"pending_payments": 4, "stale_pending_payments": 1}),
        ),
        patch.object(
            service._outbox_repo,
            "get_outbox_lag_metrics",
            new=AsyncMock(return_value={"outbox_pending": 2}),
        ),
        patch.object(
            service._webhook_repo,
            "get_retry_metrics",
            new=AsyncMock(return_value={"webhook_pending": 3}),
        ),
        patch.object(
            service._dlq_repo,
            "count_unreplayed",
            new=AsyncMock(return_value=5),
        ),
        patch(
            "app.services.metrics_service.RabbitMqOps.get_queue_depths",
            new=AsyncMock(return_value={"payments.new": 7, "payments.dlq": 2}),
        ),
    ):
        metrics = await service.collect()

    assert metrics == {
        "pending_payments": 4,
        "stale_pending_payments": 1,
        "outbox_pending": 2,
        "webhook_pending": 3,
        "dlq_fallback_unreplayed_count": 5,
        "rabbitmq_queue_depth": 7,
        "rabbitmq_dlq_depth": 2,
    }


@pytest.mark.asyncio
async def test_metrics_service_collect_ignores_rabbitmq_errors() -> None:
    session = MagicMock()
    service = MetricsService(session, stale_pending_seconds=300.0)

    with (
        patch.object(service._payment_repo, "get_pending_metrics", new=AsyncMock(return_value={})),
        patch.object(
            service._outbox_repo, "get_outbox_lag_metrics", new=AsyncMock(return_value={})
        ),
        patch.object(service._webhook_repo, "get_retry_metrics", new=AsyncMock(return_value={})),
        patch.object(service._dlq_repo, "count_unreplayed", new=AsyncMock(return_value=0)),
        patch(
            "app.services.metrics_service.RabbitMqOps.get_queue_depths",
            new=AsyncMock(side_effect=RuntimeError("rmq down")),
        ),
    ):
        metrics = await service.collect()

    assert metrics["rabbitmq_queue_depth"] == 0
    assert metrics["rabbitmq_dlq_depth"] == 0
