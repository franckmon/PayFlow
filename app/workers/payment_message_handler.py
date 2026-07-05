import asyncio
import json
import uuid

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.logger import logger
from app.core.logging.context import bind_log_context, build_log_extra
from app.repositories.dlq_fallback_repository import DlqFallbackRepository
from app.services.payment_gateway import PaymentGateway
from app.services.payment_processor import (
    AmbiguousPaymentError,
    PaymentNotFoundError,
    PaymentProcessor,
)
from app.workers.rabbitmq_publisher import RabbitMQPublisher

MAX_PROCESSING_RETRIES = 3
BACKOFF_BASE_SECONDS = 2
DLQ_PUBLISH_RETRIES = 3


class PaymentMessageHandler:
    """Processes a single RabbitMQ payment message."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        gateway: PaymentGateway,
        *,
        dlq_publisher: RabbitMQPublisher | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._gateway = gateway
        self._dlq_publisher = dlq_publisher

    async def handle_raw(self, body: bytes) -> None:
        logger.info(
            "message_received",
            extra=build_log_extra(event_type="consumer.message_received"),
        )

        try:
            payload = json.loads(body.decode("utf-8"))
            payment_id = uuid.UUID(payload["payment_id"])
            event_type = payload.get("event_type", "payment.created")
            correlation_id = payload.get("correlation_id", str(payment_id))
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            logger.exception(
                "malformed_payload",
                extra=build_log_extra(event_type="consumer.malformed_payload"),
            )
            await self._send_to_dlq(body, "malformed_payload")
            return

        bind_log_context(
            payment_id=str(payment_id),
            event_type=event_type,
            correlation_id=str(correlation_id),
        )

        for attempt in range(1, MAX_PROCESSING_RETRIES + 1):
            try:
                async with self._session_factory() as session:
                    processor = PaymentProcessor(session, self._gateway)
                    await processor.process(payment_id, correlation_id=str(correlation_id))
                return

            except PaymentNotFoundError:
                logger.error(
                    "payment_not_found",
                    extra=build_log_extra(
                        event_type="consumer.payment_not_found",
                        payment_id=str(payment_id),
                    ),
                )
                await self._send_to_dlq(body, "payment_not_found")
                return

            except AmbiguousPaymentError as exc:
                logger.warning(
                    "ambiguous_payment_deferred",
                    extra=build_log_extra(
                        event_type="consumer.ambiguous_payment_deferred",
                        payment_id=str(payment_id),
                        error=str(exc),
                    ),
                )
                return

            except SQLAlchemyError:
                logger.exception(
                    "db_failure",
                    extra=build_log_extra(
                        event_type="consumer.db_failure",
                        payment_id=str(payment_id),
                        attempt=attempt,
                    ),
                )
            except Exception:
                logger.exception(
                    "processing_error",
                    extra=build_log_extra(
                        event_type="consumer.processing_error",
                        payment_id=str(payment_id),
                        attempt=attempt,
                    ),
                )

            if attempt < MAX_PROCESSING_RETRIES:
                backoff = float(BACKOFF_BASE_SECONDS**attempt)
                logger.warning(
                    "retry_attempt",
                    extra=build_log_extra(
                        event_type="consumer.retry_attempt",
                        payment_id=str(payment_id),
                        attempt=attempt,
                        backoff_seconds=backoff,
                    ),
                )
                await asyncio.sleep(backoff)

        await self._send_to_dlq(body, "processing_failed")

    async def _send_to_dlq(self, body: bytes, reason: str) -> None:
        if self._dlq_publisher is None:
            logger.error(
                "dlq_unavailable",
                extra=build_log_extra(
                    event_type="consumer.dlq_unavailable",
                    reason=reason,
                ),
            )
            return

        last_error: str | None = None
        for attempt in range(1, DLQ_PUBLISH_RETRIES + 1):
            try:
                await self._dlq_publisher.publish_to_dlq(body, reason=reason)
                logger.error(
                    "dlq_message_sent",
                    extra=build_log_extra(
                        event_type="consumer.dlq_message_sent",
                        reason=reason,
                    ),
                )
                return
            except Exception as exc:
                last_error = str(exc)
                logger.exception(
                    "dlq_publish_failed",
                    extra=build_log_extra(
                        event_type="consumer.dlq_publish_failed",
                        reason=reason,
                        attempt=attempt,
                    ),
                )
                if attempt < DLQ_PUBLISH_RETRIES:
                    await asyncio.sleep(float(BACKOFF_BASE_SECONDS**attempt))

        settings = get_settings()
        if settings.portfolio_extensions_enabled:
            await self._persist_dlq_fallback(body, reason, last_error)

    async def _persist_dlq_fallback(
        self,
        body: bytes,
        reason: str,
        error_message: str | None,
    ) -> None:
        async with self._session_factory() as session:
            async with session.begin():
                repo = DlqFallbackRepository(session)
                record = await repo.store(
                    source="payment_consumer",
                    reason=reason,
                    body=body,
                    error_message=error_message,
                )
        logger.critical(
            "dlq_fallback_persisted",
            extra=build_log_extra(
                event_type="consumer.dlq_fallback_persisted",
                reason=reason,
                fallback_id=str(record.id),
            ),
        )
