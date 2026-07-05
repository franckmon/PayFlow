from __future__ import annotations

import contextlib

import aio_pika

from app.infrastructure.rabbitmq_constants import DLQ_QUEUE_NAME, QUEUE_NAME
from app.infrastructure.rabbitmq_topology import declare_payments_topology


async def delete_payments_queues(rabbitmq_url: str) -> None:
    """Remove main and DLQ queues."""
    connection = await aio_pika.connect_robust(rabbitmq_url)
    try:
        channel = await connection.channel()
        for queue_name in (QUEUE_NAME, DLQ_QUEUE_NAME):
            with contextlib.suppress(Exception):
                await channel.queue_delete(queue_name, if_unused=False, if_empty=False)
    finally:
        await connection.close()


async def ensure_payments_topology(rabbitmq_url: str) -> None:
    """Declare hardened exchange, main queue, DLQ, and bindings."""
    connection = await aio_pika.connect_robust(rabbitmq_url)
    try:
        channel = await connection.channel()
        await declare_payments_topology(channel)
    finally:
        await connection.close()


async def purge_payments_queue(rabbitmq_url: str) -> None:
    """Remove all messages from the main payments queue."""
    connection = await aio_pika.connect_robust(rabbitmq_url)
    try:
        channel = await connection.channel()
        queue = await channel.declare_queue(QUEUE_NAME, durable=True, passive=True)
        await queue.purge()
    finally:
        await connection.close()


async def get_one_payments_message_body(
    rabbitmq_url: str,
    *,
    timeout: float = 10.0,
) -> bytes | None:
    """Fetch and ack one message from the main queue."""
    connection = await aio_pika.connect_robust(rabbitmq_url)
    try:
        channel = await connection.channel()
        await declare_payments_topology(channel)
        queue = await channel.get_queue(QUEUE_NAME)
        message = await queue.get(timeout=timeout, fail=False)
        if message is None:
            return None
        body = message.body
        await message.ack()
        return body
    finally:
        await connection.close()
