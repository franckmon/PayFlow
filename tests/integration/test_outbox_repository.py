import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.enums import OutboxStatus
from app.repositories.outbox_repository import OutboxRepository
from tests.factories import add_payment_with_outbox, build_outbox_event, build_payment


@pytest.mark.asyncio
async def test_outbox_repository_crud_helpers(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    payment = build_payment()
    event_id = uuid.uuid4()
    async with session_factory() as session:
        async with session.begin():
            await add_payment_with_outbox(session, payment, event_id=event_id)

    async with session_factory() as session:
        async with session.begin():
            repo = OutboxRepository(session)
            event = await repo.get_by_id(event_id)
            assert event is not None
            await repo.mark_as_processing(event)
            await repo.revert_to_pending(event)
            updated = await repo.increment_retry(event_id)
            assert updated is not None
            assert updated.retry_count == 1
            sent = await repo.mark_as_sent(event_id)
            assert sent is not None
            assert sent.status == OutboxStatus.SENT


@pytest.mark.asyncio
async def test_outbox_lock_pending_events_alias(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    payment = build_payment()
    async with session_factory() as session:
        async with session.begin():
            await add_payment_with_outbox(session, payment)

    async with session_factory() as session:
        async with session.begin():
            repo = OutboxRepository(session)
            locked = await repo.lock_pending_events(limit=1)
            assert len(locked) == 1


@pytest.mark.asyncio
async def test_outbox_stale_processing_recovery(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    payment = build_payment()
    stale_time = datetime.now(UTC) - timedelta(seconds=300)
    event = build_outbox_event(payment, status=OutboxStatus.PROCESSING)
    event.updated_at = stale_time

    async with session_factory() as session:
        async with session.begin():
            session.add(payment)
            await session.flush()
            session.add(event)

    async with session_factory() as session:
        async with session.begin():
            repo = OutboxRepository(session)
            locked = await repo.lock_dispatchable_events(
                limit=1,
                stale_processing_seconds=120.0,
            )
            assert len(locked) == 1
