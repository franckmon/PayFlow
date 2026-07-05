from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.rabbitmq_ops import RabbitMqOps
from app.repositories.dlq_fallback_repository import DlqFallbackRepository
from app.repositories.outbox_repository import OutboxRepository
from app.repositories.payment_repository import PaymentRepository
from app.repositories.webhook_outbox_repository import WebhookOutboxRepository


class MetricsService:
    """Collect pending, outbox, webhook, and DLQ fallback metrics."""

    def __init__(self, session: AsyncSession, *, stale_pending_seconds: float) -> None:
        self._session = session
        self._stale_pending_seconds = stale_pending_seconds
        self._payment_repo = PaymentRepository(session)
        self._outbox_repo = OutboxRepository(session)
        self._webhook_repo = WebhookOutboxRepository(session)
        self._dlq_repo = DlqFallbackRepository(session)

    async def collect(self) -> dict[str, object]:
        pending_metrics = await self._payment_repo.get_pending_metrics(
            stale_seconds=self._stale_pending_seconds,
        )
        outbox_metrics = await self._outbox_repo.get_outbox_lag_metrics()
        webhook_metrics = await self._webhook_repo.get_retry_metrics()
        dlq_fallback_count = await self._dlq_repo.count_unreplayed()

        queue_depths: dict[str, int] = {}
        try:
            queue_depths = await RabbitMqOps().get_queue_depths()
        except Exception:
            queue_depths = {}

        return {
            **pending_metrics,
            **outbox_metrics,
            **webhook_metrics,
            "dlq_fallback_unreplayed_count": dlq_fallback_count,
            "rabbitmq_queue_depth": queue_depths.get("payments.new", 0),
            "rabbitmq_dlq_depth": queue_depths.get("payments.dlq", 0),
        }
