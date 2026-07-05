import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.enums import PaymentStatus
from app.services.payment_gateway import PaymentGatewayTimeoutError
from app.services.payment_processor import AmbiguousPaymentError, PaymentProcessor
from app.workers.payment_consumer import PaymentConsumer
from tests.factories import build_payment, build_rabbitmq_payload


class TimeoutGateway:
    async def charge(self, payment) -> None:
        raise PaymentGatewayTimeoutError("timed out")


@pytest.mark.asyncio
async def test_gateway_timeout_marks_ambiguous_not_dlq(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PORTFOLIO_EXTENSIONS_ENABLED", "true")
    get_settings.cache_clear()

    payment = build_payment()
    async with session_factory() as session:
        session.add(payment)
        await session.commit()

    async with session_factory() as session:
        processor = PaymentProcessor(session, TimeoutGateway())
        with pytest.raises(AmbiguousPaymentError):
            await processor.process(payment.id)

    async with session_factory() as session:
        from app.repositories.payment_repository import PaymentRepository

        stored = await PaymentRepository(session).get_payment_by_id(payment.id)
        assert stored is not None
        assert stored.status == PaymentStatus.PENDING
        assert stored.ambiguous_since is not None


@pytest.mark.asyncio
async def test_consumer_ack_on_ambiguous_without_dlq(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PORTFOLIO_EXTENSIONS_ENABLED", "true")
    get_settings.cache_clear()

    payment = build_payment()
    async with session_factory() as session:
        session.add(payment)
        await session.commit()

    consumer = PaymentConsumer(
        session_factory,
        "amqp://guest:guest@localhost:5672/",
        TimeoutGateway(),
    )
    consumer._handler._dlq_publisher = MagicMock()
    consumer._handler._dlq_publisher.publish_to_dlq = AsyncMock()

    message = MagicMock()
    message.body = json.dumps(build_rabbitmq_payload(payment)).encode()
    message.delivery_tag = 1
    message.ack = AsyncMock()

    await consumer._handle_message(message)

    message.ack.assert_awaited_once()
    consumer._handler._dlq_publisher.publish_to_dlq.assert_not_awaited()
