from __future__ import annotations

from faststream.rabbit import RabbitBroker, RabbitExchange, RabbitQueue

from app.infrastructure.rabbitmq_constants import (
    DLQ_QUEUE_NAME,
    DLQ_ROUTING_KEY,
    EXCHANGE_NAME,
    QUEUE_NAME,
    ROUTING_KEY,
)

_payments_exchange = RabbitExchange(EXCHANGE_NAME, durable=True)
_payments_queue = RabbitQueue(QUEUE_NAME, durable=True, routing_key=ROUTING_KEY)
_dlq_queue = RabbitQueue(DLQ_QUEUE_NAME, durable=True, routing_key=DLQ_ROUTING_KEY)


def create_broker(url: str) -> RabbitBroker:
    return RabbitBroker(url)


def payments_subscriber_queue() -> RabbitQueue:
    return _payments_queue


def payments_exchange() -> RabbitExchange:
    return _payments_exchange


def dlq_routing_key() -> str:
    return DLQ_ROUTING_KEY
