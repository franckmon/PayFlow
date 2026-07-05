from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID

import pytest

from app.infrastructure.rabbitmq_ops import DlqMessageView, RabbitMqOps
from app.workers.rabbitmq_publisher import PublishNotConfirmedError, RabbitMQPublisher


@pytest.mark.asyncio
async def test_rabbitmq_publisher_publish() -> None:
    publisher = RabbitMQPublisher("amqp://guest:guest@localhost:5672/")
    publisher._started = True
    with patch.object(publisher._broker, "publish", new=AsyncMock()) as publish:
        await publisher.publish(
            {"payment_id": "abc"},
            event_id=UUID("11111111-1111-1111-1111-111111111111"),
        )
    publish.assert_awaited_once()


@pytest.mark.asyncio
async def test_rabbitmq_publisher_not_connected_raises() -> None:
    publisher = RabbitMQPublisher("amqp://guest:guest@localhost:5672/")
    with patch.object(
        publisher._broker, "publish", new=AsyncMock(side_effect=RuntimeError("down"))
    ):
        with pytest.raises(PublishNotConfirmedError):
            await publisher.publish(
                {"payment_id": "abc"},
                event_id=UUID("11111111-1111-1111-1111-111111111111"),
            )


@pytest.mark.asyncio
async def test_rabbitmq_publisher_delivery_error_wrapped() -> None:
    publisher = RabbitMQPublisher("amqp://guest:guest@localhost:5672/")
    publisher._started = True
    with patch.object(
        publisher._broker, "publish", new=AsyncMock(side_effect=RuntimeError("nack"))
    ):
        with pytest.raises(PublishNotConfirmedError):
            await publisher.publish(
                {"payment_id": "abc"},
                event_id=UUID("11111111-1111-1111-1111-111111111111"),
            )


@pytest.mark.asyncio
async def test_rabbitmq_publisher_connect_uses_faststream() -> None:
    publisher = RabbitMQPublisher("amqp://guest:guest@localhost:5672/")
    with patch.object(publisher._broker, "start", new=AsyncMock()) as start:
        await publisher.connect()
        await publisher.close()
    start.assert_awaited_once()


@pytest.mark.asyncio
async def test_rabbitmq_publisher_ensure_connected() -> None:
    publisher = RabbitMQPublisher("amqp://guest:guest@localhost:5672/")
    with patch.object(publisher, "connect", new=AsyncMock()) as connect:
        await publisher.ensure_connected()
    connect.assert_awaited_once()


@pytest.mark.asyncio
async def test_rabbitmq_ops_queue_depths() -> None:
    mock_main = MagicMock()
    mock_main.declaration_result.message_count = 3
    mock_dlq = MagicMock()
    mock_dlq.declaration_result.message_count = 1
    mock_channel = AsyncMock()
    mock_channel.declare_queue = AsyncMock(side_effect=[mock_main, mock_dlq])
    mock_connection = AsyncMock()
    mock_connection.channel = AsyncMock(return_value=mock_channel)
    mock_connection.is_closed = False

    ops = RabbitMqOps("amqp://guest:guest@localhost:5672/")
    with patch(
        "app.infrastructure.rabbitmq_ops.aio_pika.connect_robust",
        new=AsyncMock(return_value=mock_connection),
    ):
        depths = await ops.get_queue_depths()

    assert depths["payments.new"] == 3
    assert depths["payments.dlq"] == 1


@pytest.mark.asyncio
async def test_rabbitmq_ops_peek_dlq() -> None:
    import json

    incoming = MagicMock()
    incoming.body = json.dumps({"payment_id": "x"}).encode()
    incoming.headers = {"x-dlq-reason": "processing_failed"}
    incoming.delivery_tag = 1
    incoming.nack = AsyncMock()

    mock_queue = AsyncMock()
    mock_queue.get = AsyncMock(side_effect=[incoming, None])
    mock_channel = AsyncMock()
    mock_channel.declare_queue = AsyncMock(return_value=mock_queue)
    mock_connection = AsyncMock()
    mock_connection.channel = AsyncMock(return_value=mock_channel)
    mock_connection.is_closed = False

    ops = RabbitMqOps("amqp://guest:guest@localhost:5672/")
    with patch(
        "app.infrastructure.rabbitmq_ops.aio_pika.connect_robust",
        new=AsyncMock(return_value=mock_connection),
    ):
        messages = await ops.peek_dlq_messages(limit=5)

    assert len(messages) == 1
    assert isinstance(messages[0], DlqMessageView)
    assert messages[0].reason == "processing_failed"


@pytest.mark.asyncio
async def test_rabbitmq_ops_peek_dlq_invalid_json() -> None:
    incoming = MagicMock()
    incoming.body = b"not-json"
    incoming.headers = None
    incoming.delivery_tag = 2
    incoming.nack = AsyncMock()

    mock_queue = AsyncMock()
    mock_queue.get = AsyncMock(side_effect=[incoming, None])
    mock_channel = AsyncMock()
    mock_channel.declare_queue = AsyncMock(return_value=mock_queue)
    mock_connection = AsyncMock()
    mock_connection.channel = AsyncMock(return_value=mock_channel)
    mock_connection.is_closed = False

    ops = RabbitMqOps("amqp://guest:guest@localhost:5672/")
    with patch(
        "app.infrastructure.rabbitmq_ops.aio_pika.connect_robust",
        new=AsyncMock(return_value=mock_connection),
    ):
        messages = await ops.peek_dlq_messages(limit=1)

    assert messages[0].body["raw"] == "not-json"

    incoming = MagicMock()
    incoming.body = b'{"payment_id":"x"}'
    incoming.content_type = "application/json"
    incoming.delivery_mode = 2
    incoming.headers = {}
    incoming.ack = AsyncMock()

    mock_dlq = AsyncMock()
    mock_dlq.get = AsyncMock(side_effect=[incoming, None])
    mock_exchange = AsyncMock()
    mock_channel = AsyncMock()
    mock_channel.declare_exchange = AsyncMock(return_value=mock_exchange)
    mock_channel.declare_queue = AsyncMock(return_value=mock_dlq)
    mock_connection = AsyncMock()
    mock_connection.channel = AsyncMock(return_value=mock_channel)
    mock_connection.is_closed = False

    ops = RabbitMqOps("amqp://guest:guest@localhost:5672/")
    with patch(
        "app.infrastructure.rabbitmq_ops.aio_pika.connect_robust",
        new=AsyncMock(return_value=mock_connection),
    ):
        replayed = await ops.replay_dlq_messages(limit=2)

    assert replayed == 1
    incoming.ack.assert_awaited_once()
