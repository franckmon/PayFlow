from __future__ import annotations

from typing import Any, cast

import aio_pika
from aio_pika.abc import AbstractChannel
from aio_pika.exceptions import ChannelPreconditionFailed

from app.core.config import get_settings
from app.infrastructure.rabbitmq_constants import (
    DLQ_QUEUE_NAME,
    DLQ_ROUTING_KEY,
    EXCHANGE_NAME,
    QUEUE_NAME,
    ROUTING_KEY,
    dlq_queue_arguments,
    main_queue_arguments,
)
from app.infrastructure.rabbitmq_topology_errors import RabbitMqTopologyMismatchError


def dlq_queue_arguments_from_settings(settings=None) -> dict[str, object]:
    if settings is None:
        settings = get_settings()
    return dlq_queue_arguments(
        max_length=settings.QUEUE_MAX_LENGTH,
        message_ttl_ms=settings.DLQ_MESSAGE_TTL_MS,
        enabled=settings.QUEUE_HARDENING_ENABLED,
    )


def main_queue_arguments_from_settings(settings=None) -> dict[str, object]:
    if settings is None:
        settings = get_settings()
    return main_queue_arguments(
        max_length=settings.QUEUE_MAX_LENGTH,
        enabled=settings.QUEUE_HARDENING_ENABLED,
    )


async def open_dlq_queue(
    channel: AbstractChannel,
    *,
    passive: bool = False,
) -> aio_pika.abc.AbstractQueue:
    """Open the DLQ without conflicting with an existing broker declaration."""
    if passive:
        return await channel.declare_queue(DLQ_QUEUE_NAME, durable=True, passive=True)
    return await _declare_queue_resilient(
        channel,
        DLQ_QUEUE_NAME,
        arguments=dlq_queue_arguments_from_settings(),
    )


async def open_main_queue(
    channel: AbstractChannel,
    *,
    passive: bool = False,
) -> aio_pika.abc.AbstractQueue:
    """Open the main payments queue without conflicting with an existing broker declaration."""
    if passive:
        return await channel.declare_queue(QUEUE_NAME, durable=True, passive=True)
    return await _declare_queue_resilient(
        channel,
        QUEUE_NAME,
        arguments=main_queue_arguments_from_settings(),
    )


async def _declare_queue_resilient(
    channel: AbstractChannel,
    name: str,
    *,
    arguments: dict[str, object],
) -> aio_pika.abc.AbstractQueue:
    if not arguments:
        return await channel.declare_queue(name, durable=True)
    try:
        return await channel.declare_queue(
            name,
            durable=True,
            arguments=cast(Any, arguments),
        )
    except ChannelPreconditionFailed as exc:
        settings = get_settings()
        if settings.is_production:
            raise RabbitMqTopologyMismatchError(
                queue_name=name,
                expected_arguments=arguments,
                broker_error=str(exc),
            ) from exc
        connection = getattr(channel, "connection", None)
        if connection is None:
            raise RuntimeError("RabbitMQ channel has no connection") from exc
        delete_channel = await connection.channel()
        try:
            await delete_channel.queue_delete(name, if_unused=False, if_empty=False)
        finally:
            await delete_channel.close()
        return await channel.declare_queue(
            name,
            durable=True,
            arguments=cast(Any, arguments),
        )


async def declare_payments_topology(channel: AbstractChannel) -> None:
    exchange = await channel.declare_exchange(
        EXCHANGE_NAME,
        aio_pika.ExchangeType.DIRECT,
        durable=True,
    )
    main_queue = await open_main_queue(channel)
    await main_queue.bind(exchange, routing_key=ROUTING_KEY)
    dlq = await open_dlq_queue(channel)
    await dlq.bind(exchange, routing_key=DLQ_ROUTING_KEY)
