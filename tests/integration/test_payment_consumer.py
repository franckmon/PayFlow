import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.enums import PaymentStatus
from app.services.payment_gateway import MockPaymentGateway
from app.services.webhook_service import WebhookService
from app.workers.payment_consumer import PaymentConsumer
from tests.factories import build_payment, build_rabbitmq_payload


def _make_message(body: dict, delivery_tag: int = 1) -> MagicMock:
    message = MagicMock()
    message.body = json.dumps(body).encode("utf-8")
    message.delivery_tag = delivery_tag
    message.ack = AsyncMock()
    return message


def _stub_dlq_publisher(consumer: PaymentConsumer) -> None:
    consumer._handler._dlq_publisher = MagicMock()
    consumer._handler._dlq_publisher.publish_to_dlq = AsyncMock()


@pytest.mark.asyncio
async def test_consumer_processes_message_and_delivers_webhook(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    payment = build_payment()
    async with session_factory() as session:
        session.add(payment)
        await session.commit()

    consumer = PaymentConsumer(
        session_factory,
        "amqp://guest:guest@localhost:5672/",
        MockPaymentGateway(status=PaymentStatus.SUCCEEDED),
    )
    _stub_dlq_publisher(consumer)

    with patch.object(WebhookService, "deliver", new=AsyncMock(return_value=True)) as deliver:
        await consumer._handle_message(
            _make_message(build_rabbitmq_payload(payment, correlation_id="corr-1")),
        )
        deliver.assert_awaited_once()

    async with session_factory() as session:
        from app.repositories.payment_repository import PaymentRepository

        stored = await PaymentRepository(session).get_payment_by_id(payment.id)
        assert stored is not None
        assert stored.status == PaymentStatus.SUCCEEDED


@pytest.mark.asyncio
async def test_consumer_malformed_payload_goes_to_dlq(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    consumer = PaymentConsumer(
        session_factory,
        "amqp://guest:guest@localhost:5672/",
        MockPaymentGateway(),
    )
    _stub_dlq_publisher(consumer)
    message = _make_message({"invalid": True})

    await consumer._handle_message(message)

    consumer._handler._dlq_publisher.publish_to_dlq.assert_awaited_once()
    message.ack.assert_awaited_once()


@pytest.mark.asyncio
async def test_consumer_payment_not_found_dlq(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    consumer = PaymentConsumer(
        session_factory,
        "amqp://guest:guest@localhost:5672/",
        MockPaymentGateway(),
    )
    _stub_dlq_publisher(consumer)
    payload = build_rabbitmq_payload(build_payment())

    await consumer._handle_message(_make_message(payload))

    consumer._handler._dlq_publisher.publish_to_dlq.assert_awaited_once()
    call_kwargs = consumer._handler._dlq_publisher.publish_to_dlq.await_args.kwargs
    assert call_kwargs["reason"] == "payment_not_found"


@pytest.mark.asyncio
async def test_consumer_skips_webhook_for_terminal_payment(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    payment = build_payment(status=PaymentStatus.SUCCEEDED)
    async with session_factory() as session:
        session.add(payment)
        await session.commit()

    consumer = PaymentConsumer(
        session_factory,
        "amqp://guest:guest@localhost:5672/",
        MockPaymentGateway(),
    )
    _stub_dlq_publisher(consumer)

    with patch.object(WebhookService, "deliver", new=AsyncMock(return_value=True)) as deliver:
        await consumer._handle_message(
            _make_message(build_rabbitmq_payload(payment, correlation_id="corr-recover")),
        )
        deliver.assert_not_awaited()


@pytest.mark.asyncio
async def test_consumer_db_failure_retries_then_dlq(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payment = build_payment()
    async with session_factory() as session:
        session.add(payment)
        await session.commit()

    consumer = PaymentConsumer(
        session_factory,
        "amqp://guest:guest@localhost:5672/",
        MockPaymentGateway(),
    )
    _stub_dlq_publisher(consumer)
    monkeypatch.setattr("app.workers.payment_message_handler.asyncio.sleep", AsyncMock())

    with patch(
        "app.workers.payment_message_handler.PaymentProcessor.process",
        new=AsyncMock(
            side_effect=__import__("sqlalchemy.exc", fromlist=["SQLAlchemyError"]).SQLAlchemyError(
                "db"
            )
        ),
    ):
        message = _make_message(build_rabbitmq_payload(payment))
        await consumer._handle_message(message)

    assert consumer._handler._dlq_publisher.publish_to_dlq.await_count == 1
    message.ack.assert_awaited_once()


@pytest.mark.asyncio
async def test_consumer_dlq_fallback_when_publish_fails(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PORTFOLIO_EXTENSIONS_ENABLED", "true")
    get_settings.cache_clear()

    consumer = PaymentConsumer(
        session_factory,
        "amqp://guest:guest@localhost:5672/",
        MockPaymentGateway(),
    )
    _stub_dlq_publisher(consumer)
    consumer._handler._dlq_publisher.publish_to_dlq = AsyncMock(
        side_effect=RuntimeError("broker down"),
    )
    monkeypatch.setattr("app.workers.payment_message_handler.asyncio.sleep", AsyncMock())

    body = json.dumps({"payment_id": "bad"}).encode()
    await consumer._handler._send_to_dlq(body, "test_reason")

    async with session_factory() as session:
        from sqlalchemy import select

        from app.models.dlq_fallback import DlqFallback

        result = await session.execute(select(DlqFallback))
        records = list(result.scalars().all())
        assert len(records) == 1
        assert records[0].reason == "test_reason"

    get_settings.cache_clear()
