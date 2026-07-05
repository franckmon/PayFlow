import asyncio
import contextlib
import signal

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.logger import logger
from app.core.logging.context import bind_log_context, build_log_extra
from app.core.logging.setup import setup_logging
from app.db.session import async_session_factory
from app.enums import OutboxStatus
from app.infrastructure.http_client import close_http_client
from app.repositories.webhook_outbox_repository import WebhookOutboxRepository
from app.services.webhook_service import WebhookService

MAX_RETRIES = 3
BACKOFF_BASE_SECONDS = 2


class WebhookDispatcher:
    """Delivers signed webhook callbacks from the outbox."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        poll_interval_seconds: float = 2.0,
        batch_size: int = 20,
        heartbeat_interval_seconds: float = 30.0,
        stale_processing_seconds: float = 120.0,
        failed_recovery_cooldown_seconds: float = 300.0,
        webhook_timeout_seconds: float = 5.0,
    ) -> None:
        self._session_factory = session_factory
        self._poll_interval_seconds = poll_interval_seconds
        self._batch_size = batch_size
        self._heartbeat_interval_seconds = heartbeat_interval_seconds
        self._stale_processing_seconds = stale_processing_seconds
        self._failed_recovery_cooldown_seconds = failed_recovery_cooldown_seconds
        self._webhook_service = WebhookService(timeout_seconds=webhook_timeout_seconds)
        self._running = True

    def stop(self) -> None:
        self._running = False

    async def run(self) -> None:
        logger.info(
            "webhook_dispatcher_started",
            extra=build_log_extra(event_type="webhook_dispatcher.started"),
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
                        "webhook_dispatcher_loop_error",
                        extra=build_log_extra(event_type="webhook_dispatcher.loop_error"),
                    )
                    await asyncio.sleep(self._poll_interval_seconds)
        finally:
            heartbeat_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await heartbeat_task
            logger.info(
                "webhook_dispatcher_stopped",
                extra=build_log_extra(event_type="webhook_dispatcher.stopped"),
            )

    async def _heartbeat_loop(self) -> None:
        while self._running:
            await asyncio.sleep(self._heartbeat_interval_seconds)
            logger.info(
                "heartbeat",
                extra=build_log_extra(event_type="webhook_dispatcher.heartbeat"),
            )

    async def _recover_failed_events(self) -> None:
        async with self._session_factory() as session:
            async with session.begin():
                repo = WebhookOutboxRepository(session)
                recovered = await repo.recover_failed_events(
                    limit=self._batch_size,
                    cooldown_seconds=self._failed_recovery_cooldown_seconds,
                )
        if recovered:
            logger.warning(
                "webhook_outbox_failed_recovered",
                extra=build_log_extra(
                    event_type="webhook_dispatcher.failed_recovered",
                    recovered_count=recovered,
                ),
            )

    async def _process_batch(self) -> bool:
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
        event_id = None
        log_extra: dict[str, object] = {}

        async with self._session_factory() as session:
            async with session.begin():
                repo = WebhookOutboxRepository(session)
                events = await repo.lock_dispatchable_events(
                    limit=1,
                    stale_processing_seconds=self._stale_processing_seconds,
                )
                if not events:
                    return False, 0.0

                event = events[0]
                correlation_id = str(
                    event.payload.get("correlation_id", event.payment_id),
                )
                bind_log_context(
                    payment_id=str(event.payment_id),
                    correlation_id=correlation_id,
                    event_type="webhook.delivery",
                )
                log_extra = build_log_extra(
                    event_id=str(event.id),
                    payment_id=str(event.payment_id),
                    retry_count=event.retry_count,
                )
                await repo.mark_as_processing(event)
                event_id = event.id
                webhook_url = event.webhook_url
                payload = event.payload

        assert event_id is not None

        try:
            delivered = await self._webhook_service.deliver_payload(webhook_url, payload)
        except Exception as exc:
            logger.exception(
                "webhook_delivery_error",
                extra={**log_extra, **build_log_extra(event_type="webhook_dispatcher.error")},
            )
            return True, await self._handle_failure(event_id, log_extra, str(exc))

        if delivered:
            async with self._session_factory() as session:
                async with session.begin():
                    repo = WebhookOutboxRepository(session)
                    locked_event = await repo.get_by_id_for_update(event_id)
                    if locked_event is not None and locked_event.status != OutboxStatus.SENT:
                        await repo.mark_as_sent(locked_event)
            logger.info("webhook_delivered", extra=log_extra)
            return True, 0.0

        return True, await self._handle_failure(
            event_id,
            log_extra,
            "webhook delivery failed after retries",
        )

    async def _handle_failure(
        self,
        event_id,
        log_extra: dict[str, object],
        error: str,
    ) -> float:
        async with self._session_factory() as session:
            async with session.begin():
                repo = WebhookOutboxRepository(session)
                event = await repo.get_by_id_for_update(event_id)
                if event is None:
                    return 0.0

                retry_count = await repo.increment_retry(event)
                if retry_count >= MAX_RETRIES:
                    await repo.mark_as_failed(event, error=error)
                    logger.error(
                        "webhook_failed_permanently",
                        extra={**log_extra, "retry_count": retry_count},
                    )
                    return 0.0

                await repo.revert_to_pending(event)
                event.last_error = error[:2048]
                await session.flush()
                backoff_seconds = float(BACKOFF_BASE_SECONDS**retry_count)
                logger.warning(
                    "webhook_retry_attempt",
                    extra={
                        **log_extra,
                        "retry_count": retry_count,
                        "backoff_seconds": backoff_seconds,
                    },
                )
                return backoff_seconds


async def main() -> None:
    settings = get_settings()
    setup_logging(debug=settings.DEBUG, service_name="webhook-dispatcher")

    dispatcher = WebhookDispatcher(
        async_session_factory,
        poll_interval_seconds=settings.WEBHOOK_OUTBOX_POLL_INTERVAL_SECONDS,
        batch_size=settings.OUTBOX_BATCH_SIZE,
        heartbeat_interval_seconds=settings.HEARTBEAT_INTERVAL_SECONDS,
        stale_processing_seconds=settings.STALE_PROCESSING_SECONDS,
        failed_recovery_cooldown_seconds=settings.FAILED_RECOVERY_COOLDOWN_SECONDS,
        webhook_timeout_seconds=settings.WEBHOOK_TIMEOUT_SECONDS,
    )

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, dispatcher.stop)

    try:
        await dispatcher.run()
    finally:
        await close_http_client()


if __name__ == "__main__":
    asyncio.run(main())
