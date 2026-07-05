from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.middleware import ops_cooldown as ops_cooldown_module
from app.enums import OutboxStatus, PaymentStatus
from app.repositories.outbox_repository import OutboxRepository
from app.repositories.webhook_outbox_repository import WebhookOutboxRepository
from tests.factories import build_outbox_event, build_payment


@pytest.fixture(autouse=True)
def reset_ops_cooldown() -> None:
    ops_cooldown_module._ops_cooldown = None
    yield
    ops_cooldown_module._ops_cooldown = None


@pytest.mark.asyncio
async def test_ops_metrics_endpoint(
    portfolio_api_client,
    ops_headers: dict[str, str],
) -> None:
    with patch(
        "app.api.v1.routes.ops.RabbitMqOps.get_queue_depths",
        new=AsyncMock(return_value={"payments.new": 0, "payments.dlq": 0}),
    ):
        response = await portfolio_api_client.get("/api/v1/ops/metrics", headers=ops_headers)

    assert response.status_code == 200
    body = response.json()
    assert "pending_count" in body
    assert "outbox_lag_seconds" in body


@pytest.mark.asyncio
async def test_ops_webhook_outbox_stats(
    portfolio_api_client,
    ops_headers: dict[str, str],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    payment = build_payment(status=PaymentStatus.SUCCEEDED)
    async with session_factory() as session:
        async with session.begin():
            session.add(payment)
            repo = WebhookOutboxRepository(session)
            await repo.enqueue(payment=payment, payment_status=PaymentStatus.SUCCEEDED)

    response = await portfolio_api_client.get("/api/v1/ops/webhook-outbox", headers=ops_headers)
    assert response.status_code == 200
    assert response.json()["pending"] >= 1


@pytest.mark.asyncio
async def test_ops_replay_failed_outbox(
    portfolio_api_client,
    ops_headers: dict[str, str],
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FAILED_RECOVERY_COOLDOWN_SECONDS", "0")
    get_settings.cache_clear()

    payment = build_payment()
    async with session_factory() as session:
        async with session.begin():
            session.add(payment)
            await session.flush()
            repo = OutboxRepository(session)
            event = build_outbox_event(payment)
            created = await repo.create_event(
                event_type=event.event_type,
                payload=event.payload,
                payment_id=payment.id,
                correlation_id=str(payment.id),
            )
            await repo.mark_as_failed(created)

    response = await portfolio_api_client.post(
        "/api/v1/ops/outbox/replay-failed?limit=10",
        headers=ops_headers,
    )
    assert response.status_code == 200
    assert response.json()["recovered"] == 1

    async with session_factory() as session:
        repo = OutboxRepository(session)
        events = await repo.get_by_payment_id(payment.id)
        assert events[0].status == OutboxStatus.PENDING

    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_ops_replay_failed_webhook_outbox(
    portfolio_api_client,
    ops_headers: dict[str, str],
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FAILED_RECOVERY_COOLDOWN_SECONDS", "0")
    get_settings.cache_clear()

    payment = build_payment(status=PaymentStatus.SUCCEEDED)
    async with session_factory() as session:
        async with session.begin():
            session.add(payment)
            await session.flush()
            repo = WebhookOutboxRepository(session)
            webhook = await repo.enqueue(
                payment=payment,
                payment_status=PaymentStatus.SUCCEEDED,
            )
            assert webhook is not None
            await repo.mark_as_failed(webhook, error="timeout")

    response = await portfolio_api_client.post(
        "/api/v1/ops/webhook-outbox/replay-failed?limit=10",
        headers=ops_headers,
    )
    assert response.status_code == 200
    assert response.json()["recovered"] == 1

    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_ops_dlq_replay_cooldown_returns_429(
    portfolio_api_client,
    ops_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPS_ACTION_COOLDOWN_SECONDS", "60")
    get_settings.cache_clear()
    ops_cooldown_module._ops_cooldown = None

    with patch(
        "app.api.v1.routes.ops.RabbitMqOps.replay_dlq_messages",
        new=AsyncMock(return_value=1),
    ):
        first = await portfolio_api_client.post(
            "/api/v1/ops/dlq/replay?limit=1",
            headers=ops_headers,
        )
        second = await portfolio_api_client.post(
            "/api/v1/ops/dlq/replay?limit=1",
            headers=ops_headers,
        )

    get_settings.cache_clear()
    ops_cooldown_module._ops_cooldown = None

    assert first.status_code == 200
    assert second.status_code == 429
    assert "Retry-After" in second.headers
