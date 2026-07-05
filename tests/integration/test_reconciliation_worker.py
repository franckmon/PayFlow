import json
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.enums import PaymentStatus
from app.extras.psp_gateway import TrackingPaymentGateway
from app.models.dlq_fallback import DlqFallback
from app.repositories.dlq_fallback_repository import DlqFallbackRepository
from app.repositories.outbox_repository import OutboxRepository
from app.repositories.payment_repository import PaymentRepository
from app.services.payment_gateway import MockPaymentGateway
from app.services.webhook_service import WebhookService
from app.workers.payment_consumer import PaymentConsumer
from app.workers.reconciliation_worker import ReconciliationWorker
from tests.factories import build_outbox_event, build_payment, build_rabbitmq_payload
from tests.support.rabbitmq_topology import ensure_payments_topology, get_one_payments_message_body


def _make_message(body: dict) -> MagicMock:
    message = MagicMock()
    message.body = json.dumps(body).encode("utf-8")
    message.delivery_tag = 1
    message.ack = AsyncMock()
    return message


@pytest.mark.asyncio
async def test_reconciliation_ambiguous_payment_becomes_succeeded(
    session_factory: async_sessionmaker[AsyncSession],
    rabbitmq_url: str,
) -> None:
    payment = build_payment()
    payment.ambiguous_since = datetime.now(UTC)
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
            await repo.mark_as_sent_entity(created)

    worker = ReconciliationWorker(
        session_factory,
        rabbitmq_url,
        poll_interval_seconds=0.1,
        stale_pending_seconds=1,
        batch_size=5,
    )
    worker._gateway = MockPaymentGateway(status=PaymentStatus.SUCCEEDED)

    with patch.object(WebhookService, "deliver", new=AsyncMock(return_value=True)):
        result = await worker._run_cycle()
    assert result.payments_retried >= 1

    async with session_factory() as session:
        stored = await PaymentRepository(session).get_payment_by_id(payment.id)
        assert stored is not None
        assert stored.status == PaymentStatus.SUCCEEDED
        assert stored.ambiguous_since is None


@pytest.mark.asyncio
async def test_reconciliation_ambiguous_payment_becomes_failed(
    session_factory: async_sessionmaker[AsyncSession],
    rabbitmq_url: str,
) -> None:
    payment = build_payment()
    payment.ambiguous_since = datetime.now(UTC)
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
            await repo.mark_as_sent_entity(created)

    worker = ReconciliationWorker(
        session_factory,
        rabbitmq_url,
        poll_interval_seconds=0.1,
        stale_pending_seconds=1,
        batch_size=5,
    )
    worker._gateway = MockPaymentGateway(status=PaymentStatus.FAILED)

    with patch.object(WebhookService, "deliver", new=AsyncMock(return_value=True)):
        result = await worker._run_cycle()
    assert result.payments_retried >= 1

    async with session_factory() as session:
        stored = await PaymentRepository(session).get_payment_by_id(payment.id)
        assert stored is not None
        assert stored.status == PaymentStatus.FAILED
        assert stored.ambiguous_since is None


@pytest.mark.asyncio
async def test_reconciliation_retry_is_idempotent(
    session_factory: async_sessionmaker[AsyncSession],
    rabbitmq_url: str,
) -> None:
    payment = build_payment()
    payment.ambiguous_since = datetime.now(UTC)
    gateway = TrackingPaymentGateway(status=PaymentStatus.SUCCEEDED)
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
            await repo.mark_as_sent_entity(created)

    worker = ReconciliationWorker(
        session_factory,
        rabbitmq_url,
        poll_interval_seconds=0.1,
        stale_pending_seconds=1,
        batch_size=5,
    )
    worker._gateway = gateway

    with patch.object(WebhookService, "deliver", new=AsyncMock(return_value=True)):
        await worker._run_cycle()
        await worker._run_cycle()

    assert gateway.charge_count(payment.id) == 1

    async with session_factory() as session:
        stored = await PaymentRepository(session).get_payment_by_id(payment.id)
        assert stored is not None
        assert stored.status == PaymentStatus.SUCCEEDED


@pytest.mark.asyncio
async def test_reconciliation_replays_dlq_fallback(
    session_factory: async_sessionmaker[AsyncSession],
    rabbitmq_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PORTFOLIO_EXTENSIONS_ENABLED", "true")
    get_settings.cache_clear()

    payment = build_payment()
    async with session_factory() as session:
        session.add(payment)
        await session.commit()

    body = json.dumps(build_rabbitmq_payload(payment)).encode()
    async with session_factory() as session:
        async with session.begin():
            record = await DlqFallbackRepository(session).store(
                source="payment_consumer",
                reason="processing_failed",
                body=body,
            )
        record_id = record.id

    consumer = PaymentConsumer(
        session_factory,
        rabbitmq_url,
        MockPaymentGateway(status=PaymentStatus.SUCCEEDED),
    )
    consumer._handler._dlq_publisher = MagicMock()
    consumer._handler._dlq_publisher.publish_to_dlq = AsyncMock()

    worker = ReconciliationWorker(
        session_factory,
        rabbitmq_url,
        poll_interval_seconds=0.1,
        stale_pending_seconds=300,
        batch_size=5,
    )
    worker._gateway = MockPaymentGateway(status=PaymentStatus.SUCCEEDED)

    await ensure_payments_topology(rabbitmq_url)

    result = await worker._run_cycle()
    assert result.dlq_fallback_replayed == 1

    message_body = await get_one_payments_message_body(rabbitmq_url, timeout=10)
    assert message_body is not None

    rabbit_payload = json.loads(message_body.decode("utf-8"))
    with patch.object(WebhookService, "deliver", new=AsyncMock(return_value=True)):
        await consumer._handle_message(_make_message(rabbit_payload))

    async with session_factory() as session:
        stored = await PaymentRepository(session).get_payment_by_id(payment.id)
        assert stored is not None
        assert stored.status == PaymentStatus.SUCCEEDED

        dlq_repo = DlqFallbackRepository(session)
        assert await dlq_repo.count_unreplayed() == 0

        replayed = await session.get(DlqFallback, record_id)
        assert replayed is not None
        assert replayed.replayed_at is not None

    get_settings.cache_clear()
