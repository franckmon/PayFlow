import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.dlq_fallback import DlqFallback
from app.repositories.dlq_fallback_repository import DlqFallbackRepository


@pytest.mark.asyncio
async def test_claim_unreplayed_marks_replayed_at(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        async with session.begin():
            record = await DlqFallbackRepository(session).store(
                source="payment_consumer",
                reason="processing_failed",
                body=b'{"payment_id":"00000000-0000-0000-0000-000000000001"}',
            )

    async with session_factory() as session:
        async with session.begin():
            claimed = await DlqFallbackRepository(session).claim_unreplayed(limit=1)

    assert len(claimed) == 1
    assert claimed[0].id == record.id
    assert claimed[0].replayed_at is not None

    async with session_factory() as session:
        assert await DlqFallbackRepository(session).count_unreplayed() == 0


@pytest.mark.asyncio
async def test_release_claim_restores_unreplayed(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        async with session.begin():
            record = await DlqFallbackRepository(session).store(
                source="payment_consumer",
                reason="processing_failed",
                body=b"{}",
            )

    async with session_factory() as session:
        async with session.begin():
            repo = DlqFallbackRepository(session)
            await repo.claim_unreplayed(limit=1)

    async with session_factory() as session:
        async with session.begin():
            repo = DlqFallbackRepository(session)
            await repo.release_claim(record.id)

    async with session_factory() as session:
        assert await DlqFallbackRepository(session).count_unreplayed() == 1


@pytest.mark.asyncio
async def test_mark_poisoned_stops_retries(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        async with session.begin():
            record = await DlqFallbackRepository(session).store(
                source="payment_consumer",
                reason="processing_failed",
                body=b"not-json",
            )

    async with session_factory() as session:
        async with session.begin():
            repo = DlqFallbackRepository(session)
            locked = await repo.list_unreplayed(limit=1)
            await repo.mark_poisoned(locked[0], reason="invalid JSON")

    async with session_factory() as session:
        repo = DlqFallbackRepository(session)
        assert await repo.count_unreplayed() == 0
        stored = await session.get(DlqFallback, record.id)
        assert stored is not None
        assert stored.replayed_at is not None
        assert stored.error_message == "invalid JSON"
