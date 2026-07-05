import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.domain.money import serialize_amount
from app.core.security.webhook_signature import build_signed_payload
from app.enums import OutboxStatus, PaymentStatus
from app.models.payment import Payment
from app.models.webhook_outbox import WebhookOutbox


class WebhookOutboxRepository:
    """Enqueue and dispatch webhook delivery events."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def enqueue(
        self,
        *,
        payment: Payment,
        payment_status: PaymentStatus,
        correlation_id: str | None = None,
    ) -> WebhookOutbox | None:
        existing = await self.get_by_payment_and_status(payment.id, payment_status)
        if existing is not None:
            return existing

        event = WebhookOutbox(
            payment_id=payment.id,
            payment_status=payment_status,
            webhook_url=payment.webhook_url,
            payload={},
        )
        try:
            async with self._session.begin_nested():
                self._session.add(event)
                await self._session.flush()
                event.payload = self._build_payload(
                    payment,
                    event_id=event.id,
                    correlation_id=correlation_id,
                )
                await self._session.flush()
                await self._session.refresh(event)
                return event
        except IntegrityError:
            existing = await self.get_by_payment_and_status(payment.id, payment_status)
            if existing is not None:
                return existing
            raise

    async def ensure_enqueued(
        self,
        *,
        payment: Payment,
        correlation_id: str | None = None,
    ) -> WebhookOutbox | None:
        if payment.status not in {PaymentStatus.SUCCEEDED, PaymentStatus.FAILED}:
            return None
        existing = await self.get_by_payment_and_status(payment.id, payment.status)
        if existing is not None:
            return None
        return await self.enqueue(
            payment=payment,
            payment_status=payment.status,
            correlation_id=correlation_id,
        )

    async def get_by_payment_and_status(
        self,
        payment_id: uuid.UUID,
        payment_status: PaymentStatus,
    ) -> WebhookOutbox | None:
        stmt = select(WebhookOutbox).where(
            WebhookOutbox.payment_id == payment_id,
            WebhookOutbox.payment_status == payment_status,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_payment_id(self, payment_id: uuid.UUID) -> list[WebhookOutbox]:
        stmt = (
            select(WebhookOutbox)
            .where(WebhookOutbox.payment_id == payment_id)
            .order_by(WebhookOutbox.created_at)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def lock_dispatchable_events(
        self,
        *,
        limit: int = 20,
        stale_processing_seconds: float = 120.0,
    ) -> list[WebhookOutbox]:
        stale_before = datetime.now(UTC) - timedelta(seconds=stale_processing_seconds)
        stmt = (
            select(WebhookOutbox)
            .where(
                or_(
                    WebhookOutbox.status == OutboxStatus.PENDING,
                    and_(
                        WebhookOutbox.status == OutboxStatus.PROCESSING,
                        WebhookOutbox.updated_at < stale_before,
                    ),
                ),
            )
            .order_by(WebhookOutbox.created_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def get_by_id_for_update(self, event_id: uuid.UUID) -> WebhookOutbox | None:
        stmt = select(WebhookOutbox).where(WebhookOutbox.id == event_id).with_for_update()
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def mark_as_processing(self, event: WebhookOutbox) -> None:
        event.status = OutboxStatus.PROCESSING
        await self._session.flush()

    async def mark_as_sent(self, event: WebhookOutbox) -> None:
        event.status = OutboxStatus.SENT
        event.delivered_at = datetime.now(UTC)
        event.last_error = None
        await self._session.flush()

    async def mark_as_failed(self, event: WebhookOutbox, *, error: str | None = None) -> None:
        event.status = OutboxStatus.FAILED
        if error:
            event.last_error = error[:2048]
        await self._session.flush()

    async def revert_to_pending(self, event: WebhookOutbox) -> None:
        event.status = OutboxStatus.PENDING
        await self._session.flush()

    async def increment_retry(self, event: WebhookOutbox) -> int:
        event.retry_count += 1
        await self._session.flush()
        return event.retry_count

    async def count_by_status(self) -> dict[str, int]:
        stmt = select(WebhookOutbox.status, func.count()).group_by(WebhookOutbox.status)
        result = await self._session.execute(stmt)
        counts = {status.value: count for status, count in result.all()}
        return {
            "pending": counts.get(OutboxStatus.PENDING.value, 0),
            "processing": counts.get(OutboxStatus.PROCESSING.value, 0),
            "sent": counts.get(OutboxStatus.SENT.value, 0),
            "failed": counts.get(OutboxStatus.FAILED.value, 0),
        }

    async def get_retry_metrics(self) -> dict[str, int]:
        failed_stmt = (
            select(func.count())
            .select_from(WebhookOutbox)
            .where(
                WebhookOutbox.status == OutboxStatus.FAILED,
            )
        )
        retry_stmt = select(func.coalesce(func.sum(WebhookOutbox.retry_count), 0))
        failed_result = await self._session.execute(failed_stmt)
        retry_result = await self._session.execute(retry_stmt)
        return {
            "webhook_failed_count": int(failed_result.scalar_one()),
            "webhook_retry_total": int(retry_result.scalar_one()),
        }

    async def recover_failed_events(
        self,
        *,
        limit: int = 20,
        cooldown_seconds: float = 300.0,
    ) -> int:
        cooldown_before = datetime.now(UTC) - timedelta(seconds=cooldown_seconds)
        stmt = (
            select(WebhookOutbox)
            .where(
                WebhookOutbox.status == OutboxStatus.FAILED,
                WebhookOutbox.updated_at < cooldown_before,
            )
            .order_by(WebhookOutbox.updated_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        result = await self._session.execute(stmt)
        events = list(result.scalars().all())
        for event in events:
            event.status = OutboxStatus.PENDING
            await self._session.flush()
        return len(events)

    @staticmethod
    def _build_payload(
        payment: Payment,
        *,
        event_id: uuid.UUID,
        correlation_id: str | None = None,
    ) -> dict[str, Any]:
        return build_signed_payload(
            event_id=str(event_id),
            payment_id=str(payment.id),
            status=payment.status.value,
            amount=serialize_amount(payment.amount),
            currency=payment.currency.value,
            correlation_id=correlation_id or str(payment.id),
        )
