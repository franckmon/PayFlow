import json
from dataclasses import dataclass
from typing import Any

import aio_pika
from aio_pika import ExchangeType
from aio_pika.exceptions import DeliveryError

from app.core.config import get_settings
from app.infrastructure.rabbitmq_constants import (
    DLQ_QUEUE_NAME,
    EXCHANGE_NAME,
    QUEUE_NAME,
    ROUTING_KEY,
)
from app.infrastructure.rabbitmq_topology import open_dlq_queue, open_main_queue


@dataclass(frozen=True)
class DlqMessageView:
    body: dict[str, Any]
    reason: str | None
    delivery_tag: int


class RabbitMqOps:
    def __init__(self, rabbitmq_url: str | None = None) -> None:
        self._rabbitmq_url = rabbitmq_url or get_settings().RABBITMQ_URL

    async def get_queue_depths(self) -> dict[str, int]:
        connection = await aio_pika.connect_robust(self._rabbitmq_url)
        try:
            channel = await connection.channel()
            main_queue = await open_main_queue(channel, passive=True)
            dlq = await open_dlq_queue(channel, passive=True)
            return {
                QUEUE_NAME: main_queue.declaration_result.message_count or 0,
                DLQ_QUEUE_NAME: dlq.declaration_result.message_count or 0,
            }
        finally:
            await connection.close()

    async def peek_dlq_messages(self, limit: int = 20) -> list[DlqMessageView]:
        connection = await aio_pika.connect_robust(self._rabbitmq_url)
        messages: list[DlqMessageView] = []
        try:
            channel = await connection.channel()
            queue = await open_dlq_queue(channel, passive=True)
            for _ in range(limit):
                incoming = await queue.get(fail=False, no_ack=False)
                if incoming is None:
                    break
                delivery_tag = incoming.delivery_tag
                if delivery_tag is None:
                    await incoming.nack(requeue=True)
                    continue
                try:
                    body = json.loads(incoming.body.decode("utf-8"))
                except json.JSONDecodeError:
                    body = {"raw": incoming.body.decode("utf-8", errors="replace")}
                reason = None
                if incoming.headers:
                    reason = incoming.headers.get("x-dlq-reason")
                messages.append(
                    DlqMessageView(
                        body=body,
                        reason=str(reason) if reason is not None else None,
                        delivery_tag=delivery_tag,
                    )
                )
                await incoming.nack(requeue=True)
        finally:
            await connection.close()
        return messages

    async def replay_dlq_messages(self, limit: int = 1) -> int:
        connection = await aio_pika.connect_robust(self._rabbitmq_url)
        replayed = 0
        try:
            channel = await connection.channel(publisher_confirms=True)
            exchange = await channel.declare_exchange(
                EXCHANGE_NAME,
                ExchangeType.DIRECT,
                durable=True,
            )
            dlq = await open_dlq_queue(channel, passive=True)
            for _ in range(limit):
                incoming = await dlq.get(fail=False, no_ack=False)
                if incoming is None:
                    break
                try:
                    await exchange.publish(
                        aio_pika.Message(
                            body=incoming.body,
                            content_type=incoming.content_type or "application/json",
                            delivery_mode=incoming.delivery_mode,
                            headers=dict(incoming.headers or {}),
                        ),
                        routing_key=ROUTING_KEY,
                    )
                except DeliveryError:
                    await incoming.nack(requeue=True)
                    continue
                await incoming.ack()
                replayed += 1
        finally:
            await connection.close()
        return replayed
