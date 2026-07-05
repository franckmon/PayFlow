from unittest.mock import AsyncMock

import pytest
from aio_pika.exceptions import ChannelPreconditionFailed

from app.core.config import get_settings
from app.infrastructure.rabbitmq_topology import (
    _declare_queue_resilient,
    dlq_queue_arguments_from_settings,
    open_dlq_queue,
)
from app.infrastructure.rabbitmq_topology_errors import RabbitMqTopologyMismatchError
from tests.support.production_app import apply_production_env
from tests.support.secrets import (
    TEST_API_KEY,
    TEST_OPS_API_KEY,
    TEST_WEBHOOK_SIGNING_SECRET,
)


def _apply_development_env(monkeypatch: pytest.MonkeyPatch) -> None:
    env = {
        "APP_NAME": "PayFlow",
        "APP_ENV": "development",
        "APP_VERSION": "0.1.0",
        "DEBUG": "false",
        "DATABASE_URL": "postgresql+asyncpg://u:p@localhost:5432/payflow",
        "RABBITMQ_URL": "amqp://guest:guest@localhost:5672/",
        "API_KEY": TEST_API_KEY,
        "OPS_API_KEY": TEST_OPS_API_KEY,
        "WEBHOOK_SIGNING_SECRET": TEST_WEBHOOK_SIGNING_SECRET,
    }
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()


def test_dlq_queue_arguments_from_settings_includes_message_ttl(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _apply_development_env(monkeypatch)
    monkeypatch.setenv("DLQ_MESSAGE_TTL_MS", "604800000")
    monkeypatch.setenv("QUEUE_HARDENING_ENABLED", "true")
    get_settings.cache_clear()

    arguments = dlq_queue_arguments_from_settings()

    assert arguments["x-message-ttl"] == 604800000


@pytest.mark.asyncio
async def test_open_dlq_queue_passive_does_not_pass_arguments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _apply_development_env(monkeypatch)

    mock_queue = AsyncMock()
    mock_channel = AsyncMock()
    mock_channel.declare_queue = AsyncMock(return_value=mock_queue)

    result = await open_dlq_queue(mock_channel, passive=True)

    assert result is mock_queue
    mock_channel.declare_queue.assert_awaited_once_with(
        "payments.dlq",
        durable=True,
        passive=True,
    )


@pytest.mark.asyncio
async def test_open_dlq_queue_active_declares_with_ttl_arguments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _apply_development_env(monkeypatch)
    monkeypatch.setenv("DLQ_MESSAGE_TTL_MS", "604800000")
    monkeypatch.setenv("QUEUE_HARDENING_ENABLED", "true")
    get_settings.cache_clear()

    mock_queue = AsyncMock()
    mock_channel = AsyncMock()
    mock_channel.declare_queue = AsyncMock(return_value=mock_queue)

    result = await open_dlq_queue(mock_channel, passive=False)

    assert result is mock_queue
    mock_channel.declare_queue.assert_awaited_once_with(
        "payments.dlq",
        durable=True,
        arguments={
            "x-max-length": 100_000,
            "x-overflow": "reject-publish",
            "x-message-ttl": 604800000,
        },
    )


@pytest.mark.asyncio
async def test_production_topology_mismatch_fail_fast(monkeypatch: pytest.MonkeyPatch) -> None:
    apply_production_env(monkeypatch)

    mock_channel = AsyncMock()
    mock_channel.declare_queue = AsyncMock(
        side_effect=ChannelPreconditionFailed(
            "PRECONDITION_FAILED - inequivalent arg 'x-max-length' for queue "
            "'payments.new' in vhost '/': received '50000' but current is '100000'",
        ),
    )
    expected_arguments = {"x-max-length": 50_000, "x-overflow": "reject-publish"}

    with pytest.raises(RabbitMqTopologyMismatchError) as exc_info:
        await _declare_queue_resilient(
            mock_channel,
            "payments.new",
            arguments=expected_arguments,
        )

    message = str(exc_info.value)
    assert "RabbitMQ topology mismatch detected" in message
    assert "Automatic queue recreation is disabled in production" in message
    assert "Please perform a manual topology migration" in message
    assert "Expected arguments:" in message
    assert "x-max-length" in message
    assert "Actual arguments:" in message
    assert "inequivalent arg" in message
    assert exc_info.value.queue_name == "payments.new"
    assert exc_info.value.expected_arguments == expected_arguments


@pytest.mark.asyncio
async def test_development_topology_mismatch_recreates_queue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _apply_development_env(monkeypatch)

    mock_queue = AsyncMock()
    delete_channel = AsyncMock()
    mock_connection = AsyncMock()
    mock_connection.channel = AsyncMock(return_value=delete_channel)

    mock_channel = AsyncMock()
    mock_channel.connection = mock_connection

    call_count = 0

    async def declare_side_effect(*_args, **_kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            raise ChannelPreconditionFailed("queue argument mismatch")
        return mock_queue

    mock_channel.declare_queue = AsyncMock(side_effect=declare_side_effect)

    result = await _declare_queue_resilient(
        mock_channel,
        "payments.new",
        arguments={"x-max-length": 100_000, "x-overflow": "reject-publish"},
    )

    assert result is mock_queue
    delete_channel.queue_delete.assert_awaited_once_with(
        "payments.new",
        if_unused=False,
        if_empty=False,
    )
    delete_channel.close.assert_awaited_once()
    assert mock_channel.declare_queue.await_count == 2

    get_settings.cache_clear()
