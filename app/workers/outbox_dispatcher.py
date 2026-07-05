import asyncio
import contextlib
import signal
import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.domain.money import serialize_amount
from app.core.logger import logger
from app.core.logging.context import bind_log_context, build_log_extra
from app.core.logging.setup import setup_logging
from app.db.session import async_session_factory
from app.enums import OutboxStatus
from app.infrastructure.http_client import close_http_client
from app.models.outbox import Outbox
from app.repositories.outbox_repository import OutboxRepository
from app.workers.rabbitmq_publisher import PublishNotConfirmedError, RabbitMQPublisher

MAX_RETRIES = 3
BACKOFF_BASE_SECONDS = 2


def build_rabbitmq_message(event: Outbox) -> dict[str, Any]:
    """Transform an outbox row into the RabbitMQ JSON message body."""
    payload = event.payload
    amount = serialize_amount(payload["amount"])
    payment_id = payload["payment_id"]

    return {
        "event_type": event.event_type,
        "payment_id": payment_id,
        "correlation_id": payload.get("correlation_id", payment_id),
        "amount": amount,
        "currency": payload["currency"],
        "status": payload["status"],
        "created_at": payload["created_at"],
    }


class OutboxDispatcher:
    """Polls outbox table and publishes events with publisher confirms."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        publisher: RabbitMQPublisher,
        *,
        poll_interval_seconds: float = 2.0,
        batch_size: int = 20,
        heartbeat_interval_seconds: float = 30.0,
        stale_processing_seconds: float = 120.0,
        failed_recovery_cooldown_seconds: float = 300.0,
    ) -> None:
        self._session_factory = session_factory
        self._publisher = publisher
        self._poll_interval_seconds = poll_interval_seconds
        self._batch_size = batch_size
        self._heartbeat_interval_seconds = heartbeat_interval_seconds
        self._stale_processing_seconds = stale_processing_seconds
        self._failed_recovery_cooldown_seconds = failed_recovery_cooldown_seconds
        self._running = True

    def stop(self) -> None:
        self._running = False

    async def run(self) -> None:
        logger.info(
            "outbox_dispatcher_started",
            extra=build_log_extra(event_type="dispatcher.started"),
        )
        heartbeat_task = asyncio.create_task(self._heartbeat_loop())

        try:
            while self._running:
                try:
                    await self._recover_failed_events()
                    processed = await self._process_batch()
                    if not processed:
                        await asyncio.sleep(self._poll_interval_seconds)
                except Exception:
                    logger.exception(
                        "dispatcher_loop_error",
                        extra=build_log_extra(event_type="dispatcher.loop_error"),
                    )
                    await asyncio.sleep(self._poll_interval_seconds)
        finally:
            heartbeat_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await heartbeat_task
            logger.info(
                "outbox_dispatcher_stopped",
                extra=build_log_extra(event_type="dispatcher.stopped"),
            )

    async def _heartbeat_loop(self) -> None:
        while self._running:
            await asyncio.sleep(self._heartbeat_interval_seconds)
            logger.info(
                "heartbeat",
                extra=build_log_extra(event_type="dispatcher.heartbeat"),
            )

    async def _recover_failed_events(self) -> None:
        async with self._session_factory() as session:
            async with session.begin():
                repo = OutboxRepository(session)
                recovered = await repo.recover_failed_events(
                    limit=self._batch_size,
                    cooldown_seconds=self._failed_recovery_cooldown_seconds,
                )
        if recovered:
            logger.warning(
                "outbox_failed_recovered",
                extra=build_log_extra(
                    event_type="dispatcher.failed_recovered",
                    recovered_count=recovered,
                ),
            )

    async def _process_batch(self) -> bool:
        logger.info(
            "outbox_scan_started",
            extra=build_log_extra(event_type="dispatcher.outbox_scan_started"),
        )
        processed_any = False

        for _ in range(self._batch_size):
            processed, backoff_seconds = await self._process_one()
            if not processed:
                break

            processed_any = True
            if backoff_seconds > 0:
                await asyncio.sleep(backoff_seconds)

        return processed_any

    async def _process_one(self) -> tuple[bool, float]:
        event_id: uuid.UUID | None = None
        message: dict[str, Any] | None = None
        log_extra: dict[str, Any] = {}
        was_stale = False

        async with self._session_factory() as session:
            async with session.begin():
                repo = OutboxRepository(session)
                events = await repo.lock_dispatchable_events(
                    limit=1,
                    stale_processing_seconds=self._stale_processing_seconds,
                )
                if not events:
                    return False, 0.0

                event = events[0]
                was_stale = event.status == OutboxStatus.PROCESSING
                payment_id = event.payload.get("payment_id")
                correlation_id = event.correlation_id or event.payload.get(
                    "correlation_id",
                    payment_id,
                )
                bind_log_context(
                    payment_id=payment_id,
                    correlation_id=str(correlation_id),
                    event_type=event.event_type,
                )
                log_extra = build_log_extra(
                    event_id=str(event.id),
                    payment_id=payment_id,
                    retry_count=event.retry_count,
                )

                if was_stale:
                    logger.warning(
                        "stale_processing_recovered",
                        extra={
                            **log_extra,
                            **build_log_extra(
                                event_type="dispatcher.stale_processing_recovered",
                            ),
                        },
                    )

                try:
                    message = build_rabbitmq_message(event)
                except (KeyError, TypeError, ValueError):
                    logger.exception(
                        "malformed_payload",
                        extra=build_log_extra(
                            event_type="dispatcher.malformed_payload",
                            event_id=str(event.id),
                        ),
                    )
                    await repo.mark_as_failed(event)
                    return True, 0.0

                await repo.mark_as_processing(event)
                event_id = event.id

        assert event_id is not None and message is not None

        try:
            await self._publisher.ensure_connected()
            await self._publisher.publish(message, event_id)
        except PublishNotConfirmedError:
            logger.exception(
                "publish_not_confirmed",
                extra={
                    **log_extra,
                    **build_log_extra(event_type="dispatcher.publish_not_confirmed"),
                },
            )
            backoff_seconds = await self._handle_publish_failure(event_id, log_extra)
            return True, backoff_seconds
        except Exception:
            logger.exception(
                "publish_failed",
                extra={
                    **log_extra,
                    **build_log_extra(event_type="dispatcher.publish_failed"),
                },
            )
            backoff_seconds = await self._handle_publish_failure(event_id, log_extra)
            return True, backoff_seconds

        async with self._session_factory() as session:
            async with session.begin():
                repo = OutboxRepository(session)
                locked_event = await repo.get_by_id_for_update(event_id)
                if locked_event is None:
                    return True, 0.0
                if locked_event.status == OutboxStatus.SENT:
                    return True, 0.0
                await repo.mark_as_sent_entity(locked_event)

        logger.info("outbox_event_published", extra=log_extra)
        return True, 0.0

    async def _handle_publish_failure(
        self,
        event_id: uuid.UUID,
        log_extra: dict[str, Any],
    ) -> float:
        async with self._session_factory() as session:
            async with session.begin():
                repo = OutboxRepository(session)
                event = await repo.get_by_id_for_update(event_id)
                if event is None:
                    return 0.0

                retry_count = await repo.increment_retry_entity(event)
                if retry_count >= MAX_RETRIES:
                    await repo.mark_as_failed(event)
                    logger.error(
                        "event_failed_permanently",
                        extra={**log_extra, "retry_count": retry_count},
                    )
                    return 0.0

                await repo.revert_to_pending(event)
                backoff_seconds = float(BACKOFF_BASE_SECONDS**retry_count)
                logger.warning(
                    "outbox_retry_attempt",
                    extra={
                        **log_extra,
                        "retry_count": retry_count,
                        "backoff_seconds": backoff_seconds,
                    },
                )
                return backoff_seconds


async def main() -> None:
    settings = get_settings()
    setup_logging(debug=settings.DEBUG, service_name="dispatcher")

    publisher = RabbitMQPublisher(settings.RABBITMQ_URL)
    await publisher.connect()

    dispatcher = OutboxDispatcher(
        async_session_factory,
        publisher,
        poll_interval_seconds=settings.OUTBOX_POLL_INTERVAL_SECONDS,
        batch_size=settings.OUTBOX_BATCH_SIZE,
        heartbeat_interval_seconds=settings.HEARTBEAT_INTERVAL_SECONDS,
        stale_processing_seconds=settings.STALE_PROCESSING_SECONDS,
        failed_recovery_cooldown_seconds=settings.FAILED_RECOVERY_COOLDOWN_SECONDS,
    )

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, dispatcher.stop)

    try:
        await dispatcher.run()
    finally:
        await publisher.close()
        await close_http_client()


if __name__ == "__main__":
    asyncio.run(main())
