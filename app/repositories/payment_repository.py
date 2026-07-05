import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.domain.payment_transitions import (
    TERMINAL_PAYMENT_STATUSES,
    validate_payment_transition,
)
from app.enums import Currency, OutboxStatus, PaymentStatus
from app.models.outbox import Outbox
from app.models.payment import Payment


def reconciliation_backoff_seconds(attempts: int) -> float:
    return min(300.0, float(2 ** max(attempts, 0)))


class PaymentRepository:
    """CRUD and locked reads for payments."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_payment(
        self,
        *,
        amount: Decimal,
        currency: Currency,
        description: str,
        metadata: dict[str, Any],
        idempotency_key: str,
        webhook_url: str,
        api_key_hash: str,
        payment_id: uuid.UUID | None = None,
    ) -> Payment:
        payment = Payment(
            id=payment_id or uuid.uuid4(),
            amount=amount,
            currency=currency,
            description=description,
            payment_metadata=metadata,
            idempotency_key=idempotency_key,
            webhook_url=webhook_url,
            api_key_hash=api_key_hash,
        )
        self._session.add(payment)
        await self._session.flush()
        await self._session.refresh(payment)
        return payment

    async def get_payment_by_id(self, payment_id: uuid.UUID) -> Payment | None:
        stmt = select(Payment).where(Payment.id == payment_id)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_payment_by_id_for_api_key(
        self,
        payment_id: uuid.UUID,
        *,
        api_key_hash: str,
    ) -> Payment | None:
        stmt = select(Payment).where(
            Payment.id == payment_id,
            Payment.api_key_hash == api_key_hash,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_payment_by_id_for_update(self, payment_id: uuid.UUID) -> Payment | None:
        stmt = select(Payment).where(Payment.id == payment_id).with_for_update()
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_payment_by_idempotency_key(
        self,
        idempotency_key: str,
        *,
        api_key_hash: str,
    ) -> Payment | None:
        stmt = select(Payment).where(
            Payment.idempotency_key == idempotency_key,
            Payment.api_key_hash == api_key_hash,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def transition_payment_status(
        self,
        payment_id: uuid.UUID,
        status: PaymentStatus,
    ) -> tuple[Payment | None, bool]:
        payment = await self.get_payment_by_id_for_update(payment_id)
        if payment is None:
            return None, False

        if payment.status in TERMINAL_PAYMENT_STATUSES:
            return payment, False

        validate_payment_transition(payment.status, status)
        payment.status = status
        if status in TERMINAL_PAYMENT_STATUSES:
            payment.processed_at = datetime.now(UTC)
        await self._session.flush()
        await self._session.refresh(payment)
        return payment, True

    async def mark_ambiguous(self, payment_id: uuid.UUID) -> None:
        payment = await self.get_payment_by_id_for_update(payment_id)
        if payment is None:
            return
        payment.ambiguous_since = datetime.now(UTC)
        await self._session.flush()

    async def clear_ambiguous(self, payment_id: uuid.UUID) -> None:
        payment = await self.get_payment_by_id_for_update(payment_id)
        if payment is None or payment.ambiguous_since is None:
            return
        payment.ambiguous_since = None
        await self._session.flush()

    async def increment_reconciliation_attempts(self, payment_id: uuid.UUID) -> int:
        payment = await self.get_payment_by_id_for_update(payment_id)
        if payment is None:
            return 0
        payment.reconciliation_attempts += 1
        await self._session.flush()
        return payment.reconciliation_attempts

    async def mark_reconciliation_poisoned(self, payment_id: uuid.UUID) -> None:
        payment = await self.get_payment_by_id_for_update(payment_id)
        if payment is None:
            return
        payment.reconciliation_poisoned = True
        await self._session.flush()

    async def list_reconciliation_candidates(
        self,
        *,
        stale_pending_seconds: float,
        limit: int = 20,
        max_retry_attempts: int = 10,
    ) -> list[uuid.UUID]:
        stale_before = datetime.now(UTC) - timedelta(seconds=stale_pending_seconds)
        now = datetime.now(UTC)
        stmt = (
            select(Payment.id, Payment.reconciliation_attempts, Payment.updated_at)
            .where(
                Payment.status == PaymentStatus.PENDING,
                Payment.reconciliation_poisoned.is_(False),
                or_(
                    Payment.ambiguous_since.is_not(None),
                    and_(
                        Payment.reconciliation_attempts < max_retry_attempts,
                        Payment.updated_at < stale_before,
                        Payment.id.in_(
                            select(Outbox.payment_id).where(
                                Outbox.payment_id.is_not(None),
                                Outbox.status == OutboxStatus.SENT,
                            ),
                        ),
                    ),
                ),
            )
            .order_by(Payment.updated_at)
            .limit(limit * 3)
        )
        result = await self._session.execute(stmt)
        candidates: list[uuid.UUID] = []
        for payment_id, attempts, updated_at in result.all():
            if attempts > 0:
                backoff_until = updated_at + timedelta(
                    seconds=reconciliation_backoff_seconds(attempts),
                )
                if backoff_until > now:
                    continue
            candidates.append(payment_id)
            if len(candidates) >= limit:
                break
        return candidates

    async def get_pending_metrics(self, *, stale_seconds: float) -> dict[str, int | float | None]:
        stale_before = datetime.now(UTC) - timedelta(seconds=stale_seconds)

        stmt = select(
            func.count().label("pending_count"),
            func.coalesce(
                func.extract("epoch", func.now() - func.min(Payment.created_at)),
                0.0,
            ).label("pending_max_age_seconds"),
            func.count().filter(Payment.updated_at < stale_before).label("pending_stale_count"),
            func.count().filter(Payment.ambiguous_since.is_not(None)).label("ambiguous_count"),
            func.count()
            .filter(Payment.reconciliation_poisoned.is_(True))
            .label("reconciliation_poisoned_count"),
        ).where(Payment.status == PaymentStatus.PENDING)
        result = await self._session.execute(stmt)
        row = result.one()

        pending_count = int(row.pending_count or 0)
        if pending_count == 0:
            return {
                "pending_count": 0,
                "pending_max_age_seconds": 0.0,
                "pending_stale_count": 0,
                "ambiguous_count": 0,
                "reconciliation_poisoned_count": 0,
            }

        return {
            "pending_count": pending_count,
            "pending_max_age_seconds": float(row.pending_max_age_seconds or 0.0),
            "pending_stale_count": int(row.pending_stale_count or 0),
            "ambiguous_count": int(row.ambiguous_count or 0),
            "reconciliation_poisoned_count": int(row.reconciliation_poisoned_count or 0),
        }
