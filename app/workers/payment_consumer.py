import asyncio
import contextlib
import signal

from faststream import FastStream
from faststream.middlewares.acknowledgement.config import AckPolicy
from faststream.rabbit import RabbitMessage
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.logger import logger
from app.core.logging.context import build_log_extra
from app.core.logging.setup import setup_logging
from app.db.session import async_session_factory
from app.infrastructure.faststream_broker import create_broker, payments_subscriber_queue
from app.infrastructure.http_client import close_http_client
from app.services.payment_gateway import PaymentGateway, get_payment_gateway
from app.workers.payment_message_handler import PaymentMessageHandler
from app.workers.rabbitmq_publisher import RabbitMQPublisher


class PaymentConsumer:
    """FastStream consumer for ``payments.new`` queue."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        rabbitmq_url: str,
        gateway: PaymentGateway,
        *,
        heartbeat_interval_seconds: float = 30.0,
        prefetch_count: int = 1,
    ) -> None:
        self._session_factory = session_factory
        self._rabbitmq_url = rabbitmq_url
        self._gateway = gateway
        self._heartbeat_interval_seconds = heartbeat_interval_seconds
        self._prefetch_count = prefetch_count
        self._running = True
        self._broker = create_broker(rabbitmq_url)
        self._dlq_publisher = RabbitMQPublisher(rabbitmq_url)
        self._handler = PaymentMessageHandler(
            session_factory,
            gateway,
            dlq_publisher=self._dlq_publisher,
        )
        self._app = FastStream(self._broker)
        self._subscriber_registered = False

    def _register_subscriber(self) -> None:
        if self._subscriber_registered:
            return

        queue = payments_subscriber_queue()
        broker = self._broker
        handler = self._handler

        @broker.subscriber(
            queue=queue,
            ack_policy=AckPolicy.MANUAL,
            consume_args={"prefetch_count": self._prefetch_count},
        )
        async def on_payment(body: dict, message: RabbitMessage) -> None:
            try:
                await handler.handle_raw(message.body)
            except Exception:
                logger.exception(
                    "unexpected_consumer_error",
                    extra=build_log_extra(event_type="consumer.unexpected_error"),
                )
                await handler._send_to_dlq(message.body, "unexpected_consumer_error")
            finally:
                await message.ack()

        self._subscriber_registered = True

    def stop(self) -> None:
        self._running = False

    async def run(self) -> None:
        self._register_subscriber()
        logger.info(
            "payment_consumer_started",
            extra=build_log_extra(event_type="consumer.started"),
        )
        heartbeat_task = asyncio.create_task(self._heartbeat_loop())

        try:
            await self._dlq_publisher.connect()
            await self._app.run()
        finally:
            heartbeat_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await heartbeat_task
            await self._dlq_publisher.close()
            await close_http_client()
            logger.info(
                "payment_consumer_stopped",
                extra=build_log_extra(event_type="consumer.stopped"),
            )

    async def _heartbeat_loop(self) -> None:
        while self._running:
            await asyncio.sleep(self._heartbeat_interval_seconds)
            logger.info(
                "heartbeat",
                extra=build_log_extra(event_type="consumer.heartbeat"),
            )

    async def _handle_message(self, message) -> None:
        """Backward-compatible hook for unit tests."""
        try:
            await self._handler.handle_raw(message.body)
        except Exception:
            logger.exception(
                "unexpected_consumer_error",
                extra=build_log_extra(event_type="consumer.unexpected_error"),
            )
            await self._handler._send_to_dlq(message.body, "unexpected_consumer_error")
        finally:
            if hasattr(message, "ack"):
                await message.ack()


async def main() -> None:
    settings = get_settings()
    setup_logging(debug=settings.DEBUG, service_name="consumer")

    consumer = PaymentConsumer(
        async_session_factory,
        settings.RABBITMQ_URL,
        get_payment_gateway(),
        heartbeat_interval_seconds=settings.HEARTBEAT_INTERVAL_SECONDS,
        prefetch_count=settings.CONSUMER_PREFETCH_COUNT,
    )

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, consumer.stop)

    await consumer.run()


if __name__ == "__main__":
    asyncio.run(main())
