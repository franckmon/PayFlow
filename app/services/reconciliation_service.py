import uuid
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.logger import logger
from app.core.logging.context import build_log_extra
from app.repositories.dlq_fallback_repository import DlqFallbackRepository
from app.repositories.outbox_repository import OutboxRepository
from app.repositories.payment_repository import PaymentRepository
from app.repositories.webhook_outbox_repository import WebhookOutboxRepository
from app.services.audit_service import AuditService
from app.services.payment_gateway import PaymentGateway
from app.services.payment_processor import AmbiguousPaymentError, PaymentProcessor


@dataclass
class ReconciliationResult:
    payments_retried: int = 0
    outbox_recovered: int = 0
    webhook_recovered: int = 0
    dlq_fallback_replayed: int = 0


class ReconciliationService:
    """Encapsulates recovery actions invoked by ``ReconciliationWorker``."""

    def __init__(
        self,
        session: AsyncSession,
        gateway: PaymentGateway,
        *,
        stale_pending_seconds: float,
        batch_size: int,
        max_retry_attempts: int | None = None,
        recovery_cooldown_seconds: float | None = None,
    ) -> None:
        settings = get_settings()
        self._session = session
        self._gateway = gateway
        self._stale_pending_seconds = stale_pending_seconds
        self._batch_size = batch_size
        self._max_retry_attempts = max_retry_attempts or settings.RECONCILIATION_MAX_RETRY_ATTEMPTS
        self._recovery_cooldown_seconds = (
            recovery_cooldown_seconds
            if recovery_cooldown_seconds is not None
            else settings.FAILED_RECOVERY_COOLDOWN_SECONDS
        )
        self._payment_repo = PaymentRepository(session)
        self._outbox_repo = OutboxRepository(session)
        self._webhook_repo = WebhookOutboxRepository(session)
        self._dlq_repo = DlqFallbackRepository(session)
        self._audit = AuditService(session)

    async def list_payment_candidates(self) -> list[uuid.UUID]:
        return await self._payment_repo.list_reconciliation_candidates(
            stale_pending_seconds=self._stale_pending_seconds,
            limit=self._batch_size,
            max_retry_attempts=self._max_retry_attempts,
        )

    async def retry_payment(self, payment_id: uuid.UUID) -> bool:
        payment = await self._payment_repo.get_payment_by_id(payment_id)
        if payment is None or payment.reconciliation_poisoned:
            return False
        if (
            payment.reconciliation_attempts >= self._max_retry_attempts
            and payment.ambiguous_since is None
        ):
            await self._payment_repo.mark_reconciliation_poisoned(payment_id)
            await self._audit.log(
                action="payment.reconciliation_poisoned",
                actor_type="system",
                actor_hash="system",
                resource_type="payment",
                resource_id=str(payment_id),
                details={"attempts": payment.reconciliation_attempts},
            )
            await self._session.commit()
            return False

        processor = PaymentProcessor(self._session, self._gateway)
        try:
            await processor.process(payment_id, correlation_id=str(payment_id))
        except AmbiguousPaymentError as exc:
            await self._session.rollback()
            attempts = await self._payment_repo.increment_reconciliation_attempts(payment_id)
            await self._session.commit()
            logger.warning(
                "reconciliation_payment_retry_ambiguous",
                extra=build_log_extra(
                    event_type="reconciliation.payment_retry_ambiguous",
                    payment_id=str(payment_id),
                    error=str(exc),
                    attempts=attempts,
                ),
            )
            return False
        except Exception as exc:
            await self._session.rollback()
            attempts = await self._payment_repo.increment_reconciliation_attempts(payment_id)
            logger.warning(
                "reconciliation_payment_retry_failed",
                extra=build_log_extra(
                    event_type="reconciliation.payment_retry_failed",
                    payment_id=str(payment_id),
                    error=str(exc),
                    attempts=attempts,
                ),
            )
            if attempts >= self._max_retry_attempts:
                await self._payment_repo.mark_reconciliation_poisoned(payment_id)
                await self._audit.log(
                    action="payment.reconciliation_poisoned",
                    actor_type="system",
                    actor_hash="system",
                    resource_type="payment",
                    resource_id=str(payment_id),
                    details={"attempts": attempts, "error": str(exc)},
                )
            await self._session.commit()
            return False

        await self._payment_repo.increment_reconciliation_attempts(payment_id)
        await self._session.commit()
        return True

    async def recover_failed_outbox(self) -> int:
        return await self._outbox_repo.recover_failed_events(
            limit=self._batch_size,
            cooldown_seconds=self._recovery_cooldown_seconds,
        )

    async def recover_failed_webhooks(self, *, cooldown_seconds: float | None = None) -> int:
        return await self._webhook_repo.recover_failed_events(
            limit=self._batch_size,
            cooldown_seconds=(
                cooldown_seconds
                if cooldown_seconds is not None
                else self._recovery_cooldown_seconds
            ),
        )

    async def claim_dlq_fallback_candidates(self, *, limit: int = 1):
        return await self._dlq_repo.claim_unreplayed(limit=limit)

    async def release_dlq_fallback_claim(self, record_id: uuid.UUID) -> None:
        await self._dlq_repo.release_claim(record_id)

    async def mark_dlq_fallback_poisoned(self, record, *, reason: str) -> None:
        await self._dlq_repo.mark_poisoned(record, reason=reason)
