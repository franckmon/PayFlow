import asyncio
import contextlib
import json
import signal

import aio_pika
from aio_pika import DeliveryMode, ExchangeType
from aio_pika.exceptions import DeliveryError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.logger import logger
from app.core.logging.context import build_log_extra
from app.core.logging.setup import setup_logging
from app.db.session import async_session_factory
from app.infrastructure.http_client import close_http_client
from app.infrastructure.rabbitmq_constants import EXCHANGE_NAME, ROUTING_KEY
from app.services.payment_gateway import get_payment_gateway
from app.services.reconciliation_service import ReconciliationResult, ReconciliationService


class ReconciliationWorker:
    """Background recovery loop for ambiguous, stale, and failed pipeline events."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        rabbitmq_url: str,
        *,
        poll_interval_seconds: float = 30.0,
        stale_pending_seconds: float = 300.0,
        batch_size: int = 20,
        heartbeat_interval_seconds: float = 30.0,
    ) -> None:
        self._session_factory = session_factory
        self._rabbitmq_url = rabbitmq_url
        self._poll_interval_seconds = poll_interval_seconds
        self._stale_pending_seconds = stale_pending_seconds
        self._batch_size = batch_size
        self._heartbeat_interval_seconds = heartbeat_interval_seconds
        self._running = True
        self._gateway = get_payment_gateway()

    def stop(self) -> None:
        self._running = False

    async def run(self) -> None:
        logger.info(
            "reconciliation_worker_started",
            extra=build_log_extra(event_type="reconciliation.started"),
        )
        heartbeat_task = asyncio.create_task(self._heartbeat_loop())
        try:
            while self._running:
                try:
                    result = await self._run_cycle()
                    if any(
                        (
                            result.payments_retried,
                            result.outbox_recovered,
                            result.webhook_recovered,
                            result.dlq_fallback_replayed,
                        ),
                    ):
                        logger.info(
                            "reconciliation_cycle_complete",
                            extra=build_log_extra(
                                event_type="reconciliation.cycle_complete",
                                payments_retried=result.payments_retried,
                                outbox_recovered=result.outbox_recovered,
                                webhook_recovered=result.webhook_recovered,
                                dlq_fallback_replayed=result.dlq_fallback_replayed,
                            ),
                        )
                except Exception:
                    logger.exception(
                        "reconciliation_cycle_error",
                        extra=build_log_extra(event_type="reconciliation.cycle_error"),
                    )
                await asyncio.sleep(self._poll_interval_seconds)
        finally:
            heartbeat_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await heartbeat_task
            logger.info(
                "reconciliation_worker_stopped",
                extra=build_log_extra(event_type="reconciliation.stopped"),
            )

    async def _heartbeat_loop(self) -> None:
        while self._running:
            await asyncio.sleep(self._heartbeat_interval_seconds)
            logger.info(
                "heartbeat",
                extra=build_log_extra(event_type="reconciliation.heartbeat"),
            )

    async def _run_cycle(self) -> ReconciliationResult:
        result = ReconciliationResult()

        async with self._session_factory() as session:
            service = ReconciliationService(
                session,
                self._gateway,
                stale_pending_seconds=self._stale_pending_seconds,
                batch_size=self._batch_size,
            )
            payment_ids = await service.list_payment_candidates()

        for payment_id in payment_ids:
            async with self._session_factory() as session:
                service = ReconciliationService(
                    session,
                    self._gateway,
                    stale_pending_seconds=self._stale_pending_seconds,
                    batch_size=self._batch_size,
                )
                if await service.retry_payment(payment_id):
                    result.payments_retried += 1

        async with self._session_factory() as session:
            async with session.begin():
                service = ReconciliationService(
                    session,
                    self._gateway,
                    stale_pending_seconds=self._stale_pending_seconds,
                    batch_size=self._batch_size,
                )
                result.outbox_recovered = await service.recover_failed_outbox()
                result.webhook_recovered = await service.recover_failed_webhooks(cooldown_seconds=0)

        result.dlq_fallback_replayed = await self._replay_dlq_fallback()
        return result

    async def _replay_dlq_fallback(self) -> int:
        """Republish stored message bodies when DLQ publish previously failed."""
        connection = await aio_pika.connect_robust(self._rabbitmq_url)
        replayed = 0
        try:
            channel = await connection.channel(publisher_confirms=True)
            exchange = await channel.declare_exchange(
                EXCHANGE_NAME,
                ExchangeType.DIRECT,
                durable=True,
            )
            for _ in range(self._batch_size):
                async with self._session_factory() as session:
                    async with session.begin():
                        service = ReconciliationService(
                            session,
                            self._gateway,
                            stale_pending_seconds=self._stale_pending_seconds,
                            batch_size=self._batch_size,
                        )
                        records = await service.claim_dlq_fallback_candidates(limit=1)
                        if not records:
                            break
                        record = records[0]
                        record_id = record.id
                        body = bytes(record.body)
                        try:
                            json.loads(body.decode("utf-8"))
                        except json.JSONDecodeError:
                            await service.mark_dlq_fallback_poisoned(
                                record,
                                reason="invalid JSON",
                            )
                            logger.warning(
                                "dlq_fallback_invalid_json",
                                extra=build_log_extra(
                                    event_type="reconciliation.dlq_fallback_invalid_json",
                                    record_id=str(record_id),
                                ),
                            )
                            continue

                try:
                    await exchange.publish(
                        aio_pika.Message(
                            body=body,
                            content_type="application/json",
                            delivery_mode=DeliveryMode.PERSISTENT,
                        ),
                        routing_key=ROUTING_KEY,
                    )
                except DeliveryError:
                    logger.warning(
                        "dlq_fallback_publish_not_confirmed",
                        extra=build_log_extra(
                            event_type="reconciliation.dlq_fallback_publish_not_confirmed",
                            record_id=str(record_id),
                        ),
                    )
                    async with self._session_factory() as session:
                        async with session.begin():
                            service = ReconciliationService(
                                session,
                                self._gateway,
                                stale_pending_seconds=self._stale_pending_seconds,
                                batch_size=self._batch_size,
                            )
                            await service.release_dlq_fallback_claim(record_id)
                    continue
                replayed += 1
        finally:
            await connection.close()
        return replayed


async def main() -> None:
    settings = get_settings()
    setup_logging(debug=settings.DEBUG, service_name="reconciliation")

    worker = ReconciliationWorker(
        async_session_factory,
        settings.RABBITMQ_URL,
        poll_interval_seconds=settings.RECONCILIATION_POLL_INTERVAL_SECONDS,
        stale_pending_seconds=settings.RECONCILIATION_STALE_PENDING_SECONDS,
        batch_size=settings.RECONCILIATION_BATCH_SIZE,
        heartbeat_interval_seconds=settings.HEARTBEAT_INTERVAL_SECONDS,
    )

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, worker.stop)

    await worker.run()


if __name__ == "__main__":

    async def _run() -> None:
        try:
            await main()
        finally:
            await close_http_client()

    asyncio.run(_run())
