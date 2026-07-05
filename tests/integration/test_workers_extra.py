from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.services.payment_gateway import MockPaymentGateway
from app.workers.outbox_dispatcher import OutboxDispatcher
from app.workers.payment_consumer import PaymentConsumer
from tests.factories import (
    add_payment_with_outbox,
    build_payment,
    build_rabbitmq_payload,
)


def _stub_dlq_publisher(consumer: PaymentConsumer) -> None:
    consumer._handler._dlq_publisher = MagicMock()
    consumer._handler._dlq_publisher.publish_to_dlq = AsyncMock()


@pytest.mark.asyncio
async def test_dispatcher_process_batch(
    session_factory: async_sessionmaker[AsyncSession],
    mock_publisher: AsyncMock,
) -> None:
    payment = build_payment()
    async with session_factory() as session:
        async with session.begin():
            await add_payment_with_outbox(session, payment)

    dispatcher = OutboxDispatcher(session_factory, mock_publisher, batch_size=2)
    processed = await dispatcher._process_batch()
    assert processed is True


@pytest.mark.asyncio
async def test_dispatcher_stop_flag(
    session_factory: async_sessionmaker[AsyncSession],
    mock_publisher: AsyncMock,
) -> None:
    dispatcher = OutboxDispatcher(session_factory, mock_publisher)
    dispatcher.stop()
    assert dispatcher._running is False


@pytest.mark.asyncio
async def test_consumer_sqlalchemy_error_retries(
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

    message = MagicMock()
    message.body = __import__("json").dumps(build_rabbitmq_payload(payment)).encode()
    message.delivery_tag = 1
    message.ack = AsyncMock()

    with patch(
        "app.workers.payment_message_handler.PaymentProcessor.process",
        new=AsyncMock(side_effect=SQLAlchemyError("db")),
    ):
        await consumer._handle_message(message)

    consumer._handler._dlq_publisher.publish_to_dlq.assert_awaited_once()
    assert (
        consumer._handler._dlq_publisher.publish_to_dlq.await_args.kwargs["reason"]
        == "processing_failed"
    )


@pytest.mark.asyncio
async def test_consumer_handle_message_survives_unexpected_errors(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    import json

    payment = build_payment()
    message = MagicMock()
    message.body = json.dumps(build_rabbitmq_payload(payment)).encode()
    message.ack = AsyncMock()

    consumer = PaymentConsumer(
        session_factory,
        "amqp://guest:guest@localhost:5672/",
        MockPaymentGateway(),
    )
    _stub_dlq_publisher(consumer)

    with patch.object(
        consumer._handler,
        "handle_raw",
        new=AsyncMock(side_effect=RuntimeError("boom")),
    ):
        await consumer._handle_message(message)

    consumer._handler._dlq_publisher.publish_to_dlq.assert_awaited_once()
    message.ack.assert_awaited_once()


@pytest.mark.asyncio
async def test_consumer_run_starts_faststream_app(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    consumer = PaymentConsumer(
        session_factory,
        "amqp://guest:guest@localhost:5672/",
        MockPaymentGateway(),
    )
    consumer._dlq_publisher.connect = AsyncMock()
    consumer._dlq_publisher.close = AsyncMock()
    consumer._app.run = AsyncMock()
    monkeypatch.setattr(consumer, "_heartbeat_loop", AsyncMock())

    await consumer.run()

    consumer._dlq_publisher.connect.assert_awaited_once()
    consumer._app.run.assert_awaited_once()


@pytest.mark.asyncio
async def test_health_checks_success_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.health import checks

    class OkCtx:
        async def __aenter__(self) -> AsyncMock:
            conn = AsyncMock()
            conn.execute = AsyncMock()
            return conn

        async def __aexit__(self, *_args: object) -> None:
            return None

    class OkEngine:
        def connect(self) -> OkCtx:
            return OkCtx()

    monkeypatch.setattr(checks, "engine", OkEngine())

    mock_connection = MagicMock()
    mock_connection.is_closed = False
    mock_connection.close = AsyncMock()
    monkeypatch.setattr(
        "app.core.health.checks.aio_pika.connect_robust",
        AsyncMock(return_value=mock_connection),
    )

    assert await checks.check_database() is True
    assert await checks.check_rabbitmq() is True


@pytest.mark.asyncio
async def test_health_checks_failure_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.health import checks

    class BrokenCtx:
        async def __aenter__(self) -> None:
            raise RuntimeError("db")

        async def __aexit__(self, *_args: object) -> None:
            return None

    class BrokenEngine:
        def connect(self) -> BrokenCtx:
            return BrokenCtx()

    monkeypatch.setattr(checks, "engine", BrokenEngine())
    assert await checks.check_database() is False

    monkeypatch.setattr(
        "app.core.health.checks.aio_pika.connect_robust",
        AsyncMock(side_effect=RuntimeError("rmq")),
    )
    assert await checks.check_rabbitmq() is False
