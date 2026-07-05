import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.domain.payment_transitions import TERMINAL_PAYMENT_STATUSES
from app.enums import OutboxStatus
from app.repositories.outbox_repository import OutboxRepository
from app.repositories.payment_repository import PaymentRepository
from app.repositories.webhook_outbox_repository import WebhookOutboxRepository


class PaymentTraceService:
    """Build end-to-end stage checklist for a single payment."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._payment_repo = PaymentRepository(session)
        self._outbox_repo = OutboxRepository(session)
        self._webhook_repo = WebhookOutboxRepository(session)

    async def get_payment_trace(self, payment_id: uuid.UUID) -> dict[str, object]:
        """Return pipeline stages, statuses, and correlation_id for a payment."""
        payment = await self._payment_repo.get_payment_by_id(payment_id)
        outbox_events = await self._outbox_repo.get_by_payment_id(payment_id)
        webhook_events = await self._webhook_repo.get_by_payment_id(payment_id)

        api_payment_created = payment is not None
        outbox_event_stored = len(outbox_events) > 0
        outbox_sent = any(event.status == OutboxStatus.SENT for event in outbox_events)
        payment_processed = payment is not None and payment.status in TERMINAL_PAYMENT_STATUSES
        webhook_enqueued = len(webhook_events) > 0
        webhook_delivered = any(event.status == OutboxStatus.SENT for event in webhook_events)
        webhook_failed = any(event.status == OutboxStatus.FAILED for event in webhook_events)

        correlation_id = None
        if outbox_events and outbox_events[0].correlation_id:
            correlation_id = outbox_events[0].correlation_id
        elif payment is not None:
            correlation_id = str(payment.id)

        stages = {
            "api_payment_created": api_payment_created,
            "db_payment_persisted": api_payment_created,
            "outbox_event_stored": outbox_event_stored,
            "outbox_published": outbox_sent,
            "consumer_processed": payment_processed,
            "webhook_enqueued": webhook_enqueued,
            "webhook_delivered": webhook_delivered,
        }

        return {
            "payment_id": str(payment_id),
            "correlation_id": correlation_id,
            "payment_status": payment.status.value if payment else None,
            "outbox_statuses": [event.status.value for event in outbox_events],
            "webhook_statuses": [event.status.value for event in webhook_events],
            "webhook_failed": webhook_failed,
            "stages": stages,
            "trace_complete": all(stages.values()),
        }
