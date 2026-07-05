import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.enums import PaymentStatus
from app.repositories.payment_repository import PaymentRepository
from app.services.payment_gateway import MockPaymentGateway
from app.services.webhook_service import WebhookService
from app.workers.payment_consumer import PaymentConsumer
from app.workers.rabbitmq_publisher import RabbitMQPublisher
from tests.factories import build_payment, build_rabbitmq_payload
from tests.support.rabbitmq_topology import delete_payments_queues, ensure_payments_topology


@pytest.mark.asyncio
async def test_consumer_consumes_with_queue_hardening_enabled(
    session_factory: async_sessionmaker[AsyncSession],
    rabbitmq_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("QUEUE_HARDENING_ENABLED", "true")
    monkeypatch.setenv("QUEUE_MAX_LENGTH", "100000")
    get_settings.cache_clear()

    await delete_payments_queues(rabbitmq_url)
    await ensure_payments_topology(rabbitmq_url)

    try:
        payment = build_payment()
        async with session_factory() as session:
            async with session.begin():
                session.add(payment)

        publisher = RabbitMQPublisher(rabbitmq_url)
        await publisher.connect()
        await publisher.publish(
            build_rabbitmq_payload(payment, correlation_id="corr-hardening"),
            event_id=uuid.uuid4(),
        )
        await publisher.close()

        consumer = PaymentConsumer(
            session_factory,
            rabbitmq_url,
            MockPaymentGateway(status=PaymentStatus.SUCCEEDED),
        )
        consumer._handler._dlq_publisher = AsyncMock()

        from tests.support.rabbitmq_topology import get_one_payments_message_body

        body = await get_one_payments_message_body(rabbitmq_url, timeout=10)
        assert body is not None

        message = MagicMock()
        message.body = body
        message.ack = AsyncMock()

        with patch.object(WebhookService, "deliver", new=AsyncMock(return_value=True)):
            await consumer._handle_message(message)

        async with session_factory() as session:
            stored = await PaymentRepository(session).get_payment_by_id(payment.id)
            assert stored is not None
            assert stored.status == PaymentStatus.SUCCEEDED
    finally:
        monkeypatch.setenv("QUEUE_HARDENING_ENABLED", "false")
        get_settings.cache_clear()
        await delete_payments_queues(rabbitmq_url)
        await ensure_payments_topology(rabbitmq_url)
        get_settings.cache_clear()
