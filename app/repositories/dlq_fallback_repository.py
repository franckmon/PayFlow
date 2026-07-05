import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.dlq_fallback import DlqFallback


class DlqFallbackRepository:
    """Store and replay raw message bodies when RabbitMQ DLQ publish fails."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def store(
        self,
        *,
        source: str,
        reason: str,
        body: bytes,
        error_message: str | None = None,
    ) -> DlqFallback:
        record = DlqFallback(
            source=source,
            reason=reason,
            body=body,
            error_message=error_message,
        )
        self._session.add(record)
        await self._session.flush()
        await self._session.refresh(record)
        return record

    async def list_unreplayed(self, *, limit: int = 20) -> list[DlqFallback]:
        stmt = (
            select(DlqFallback)
            .where(DlqFallback.replayed_at.is_(None))
            .order_by(DlqFallback.created_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def claim_unreplayed(self, *, limit: int = 1) -> list[DlqFallback]:
        """Lock unreplayed rows and mark them replayed before broker publish."""
        records = await self.list_unreplayed(limit=limit)
        if not records:
            return []
        now = datetime.now(UTC)
        for record in records:
            record.replayed_at = now
        await self._session.flush()
        return records

    async def release_claim(self, record_id: uuid.UUID) -> None:
        record = await self._session.get(DlqFallback, record_id)
        if record is None or record.replayed_at is None:
            return
        record.replayed_at = None
        await self._session.flush()

    async def mark_poisoned(self, record: DlqFallback, *, reason: str) -> None:
        record.replayed_at = datetime.now(UTC)
        record.error_message = reason[:2048]
        await self._session.flush()

    async def count_unreplayed(self) -> int:
        from sqlalchemy import func

        stmt = (
            select(func.count())
            .select_from(DlqFallback)
            .where(
                DlqFallback.replayed_at.is_(None),
            )
        )
        result = await self._session.execute(stmt)
        return int(result.scalar_one())
