import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.enums import OutboxStatus
from app.models.outbox import Outbox


class OutboxRepository:
    """Data access for the transactional outbox table."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_event(
        self,
        *,
        event_type: str,
        payload: dict[str, Any],
        event_id: uuid.UUID | None = None,
        payment_id: uuid.UUID | None = None,
        correlation_id: str | None = None,
    ) -> Outbox:
        event = Outbox(
            id=event_id or uuid.uuid4(),
            event_type=event_type,
            payload=payload,
            payment_id=payment_id,
            correlation_id=correlation_id,
        )
        self._session.add(event)
        await self._session.flush()
        await self._session.refresh(event)
        return event

    async def ensure_payment_created_event(
        self,
        *,
        payment_id: uuid.UUID,
        payload: dict[str, Any],
        correlation_id: str,
    ) -> bool:
        stmt = (
            insert(Outbox)
            .values(
                id=uuid.uuid4(),
                payment_id=payment_id,
                event_type="payment.created",
                payload=payload,
                correlation_id=correlation_id,
            )
            .on_conflict_do_nothing(constraint="uq_outbox_payment_id_event_type")
        )
        cursor = await self._session.execute(stmt)
        rowcount = getattr(cursor, "rowcount", 0) or 0
        return rowcount > 0

    async def get_outbox_lag_metrics(self) -> dict[str, int | float | None]:
        now = datetime.now(UTC)
        pending_stmt = (
            select(Outbox)
            .where(Outbox.status == OutboxStatus.PENDING)
            .order_by(Outbox.created_at)
            .limit(1)
        )
        result = await self._session.execute(pending_stmt)
        oldest = result.scalar_one_or_none()
        counts = await self.count_by_status()
        lag_seconds = None
        if oldest is not None:
            lag_seconds = (now - oldest.created_at).total_seconds()
        return {
            **counts,
            "outbox_lag_seconds": lag_seconds,
        }

    async def get_by_payment_id(self, payment_id: uuid.UUID) -> list[Outbox]:
        stmt = select(Outbox).where(Outbox.payment_id == payment_id).order_by(Outbox.created_at)
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def get_pending_events(self, limit: int = 100) -> list[Outbox]:
        stmt = (
            select(Outbox)
            .where(Outbox.status == OutboxStatus.PENDING)
            .order_by(Outbox.created_at)
            .limit(limit)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def lock_dispatchable_events(
        self,
        *,
        limit: int = 20,
        stale_processing_seconds: float = 120.0,
    ) -> list[Outbox]:
        """Lock pending or stale-processing events for dispatch."""
        stale_before = datetime.now(UTC) - timedelta(seconds=stale_processing_seconds)
        stmt = (
            select(Outbox)
            .where(
                or_(
                    Outbox.status == OutboxStatus.PENDING,
                    and_(
                        Outbox.status == OutboxStatus.PROCESSING,
                        Outbox.updated_at < stale_before,
                    ),
                ),
            )
            .order_by(Outbox.created_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def lock_pending_events(self, limit: int = 20) -> list[Outbox]:
        return await self.lock_dispatchable_events(limit=limit)

    async def get_by_id(self, event_id: uuid.UUID) -> Outbox | None:
        return await self._get_by_id(event_id)

    async def get_by_id_for_update(self, event_id: uuid.UUID) -> Outbox | None:
        stmt = select(Outbox).where(Outbox.id == event_id).with_for_update()
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def mark_as_processing(self, event: Outbox) -> None:
        event.status = OutboxStatus.PROCESSING
        await self._session.flush()

    async def revert_to_pending(self, event: Outbox) -> None:
        event.status = OutboxStatus.PENDING
        await self._session.flush()

    async def mark_as_sent(self, event_id: uuid.UUID) -> Outbox | None:
        event = await self._get_by_id(event_id)
        if event is None:
            return None

        event.status = OutboxStatus.SENT
        await self._session.flush()
        await self._session.refresh(event)
        return event

    async def mark_as_sent_entity(self, event: Outbox) -> None:
        event.status = OutboxStatus.SENT
        await self._session.flush()

    async def mark_as_failed(self, event: Outbox) -> None:
        event.status = OutboxStatus.FAILED
        await self._session.flush()

    async def increment_retry(self, event_id: uuid.UUID) -> Outbox | None:
        event = await self._get_by_id(event_id)
        if event is None:
            return None

        event.retry_count += 1
        await self._session.flush()
        await self._session.refresh(event)
        return event

    async def increment_retry_entity(self, event: Outbox) -> int:
        event.retry_count += 1
        await self._session.flush()
        return event.retry_count

    async def count_by_status(self) -> dict[str, int]:
        stmt = select(Outbox.status, func.count()).group_by(Outbox.status)
        result = await self._session.execute(stmt)
        counts = {status.value: count for status, count in result.all()}
        return {
            "pending": counts.get(OutboxStatus.PENDING.value, 0),
            "processing": counts.get(OutboxStatus.PROCESSING.value, 0),
            "sent": counts.get(OutboxStatus.SENT.value, 0),
            "failed": counts.get(OutboxStatus.FAILED.value, 0),
        }

    async def recover_failed_events(
        self,
        *,
        limit: int = 20,
        cooldown_seconds: float = 300.0,
    ) -> int:
        cooldown_before = datetime.now(UTC) - timedelta(seconds=cooldown_seconds)
        stmt = (
            select(Outbox)
            .where(
                Outbox.status == OutboxStatus.FAILED,
                Outbox.updated_at < cooldown_before,
            )
            .order_by(Outbox.updated_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        result = await self._session.execute(stmt)
        events = list(result.scalars().all())
        for event in events:
            event.status = OutboxStatus.PENDING
            await self._session.flush()
        return len(events)

    async def _get_by_id(self, event_id: uuid.UUID) -> Outbox | None:
        stmt = select(Outbox).where(Outbox.id == event_id)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()
