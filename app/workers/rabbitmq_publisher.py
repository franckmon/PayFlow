import json
import uuid
from typing import Any

from faststream.rabbit import RabbitBroker

from app.core.logger import logger
from app.core.logging.context import build_log_extra
from app.infrastructure.faststream_broker import payments_exchange
from app.infrastructure.rabbitmq_constants import QUEUE_NAME, ROUTING_KEY


class PublishNotConfirmedError(RuntimeError):
    """Raised when the broker does not confirm a publish."""


class RabbitMQPublisher:
    """Publishes JSON messages to the payments exchange using FastStream."""

    def __init__(self, rabbitmq_url: str) -> None:
        self._rabbitmq_url = rabbitmq_url
        self._broker = RabbitBroker(self._rabbitmq_url)
        self._started = False

    async def connect(self) -> None:
        if not self._started:
            await self._broker.start()
            self._started = True
        logger.info(
            "rabbitmq_connected",
            extra=build_log_extra(
                event_type="rabbitmq.connected",
                exchange=payments_exchange().name,
                queue=QUEUE_NAME,
            ),
        )

    async def close(self) -> None:
        if self._started:
            await self._broker.stop()
            self._started = False

    async def publish(self, message: dict[str, Any], event_id: uuid.UUID) -> None:
        try:
            await self._broker.publish(
                json.dumps(message).encode("utf-8"),
                exchange=payments_exchange(),
                routing_key=ROUTING_KEY,
                message_id=str(event_id),
                content_type="application/json",
                persist=True,
            )
        except Exception as exc:
            raise PublishNotConfirmedError("Broker did not confirm publish") from exc

    async def ensure_connected(self) -> None:
        if not self._started:
            await self.connect()

    async def publish_to_dlq(self, body: bytes, *, reason: str) -> None:
        from app.infrastructure.faststream_broker import dlq_routing_key

        await self._broker.publish(
            body,
            exchange=payments_exchange(),
            routing_key=dlq_routing_key(),
            persist=True,
            headers={"x-dlq-reason": reason},
        )
