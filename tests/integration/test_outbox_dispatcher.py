import uuid
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.enums import OutboxStatus
from app.models.outbox import Outbox
from app.repositories.outbox_repository import OutboxRepository
from app.workers.outbox_dispatcher import (
    MAX_RETRIES,
    OutboxDispatcher,
    build_rabbitmq_message,
)
from app.workers.rabbitmq_publisher import PublishNotConfirmedError
from tests.factories import build_outbox_event, build_payment


def test_build_rabbitmq_message() -> None:
    payment = build_payment()
    event = build_outbox_event(payment)
    message = build_rabbitmq_message(event)
    assert message["payment_id"] == str(payment.id)
    assert message["amount"] == str(payment.amount)


@pytest.mark.asyncio
async def test_dispatcher_publishes_and_marks_sent(
    session_factory: async_sessionmaker[AsyncSession],
    mock_publisher: AsyncMock,
) -> None:
    payment = build_payment()
    async with session_factory() as session:
        async with session.begin():
            session.add(payment)
            await session.flush()
            repo = OutboxRepository(session)
            await repo.create_event(
                event_type="payment.created",
                payload=build_outbox_event(payment).payload,
                payment_id=payment.id,
                correlation_id=str(payment.id),
            )

    dispatcher = OutboxDispatcher(session_factory, mock_publisher, batch_size=1)
    processed, _ = await dispatcher._process_one()

    assert processed is True
    mock_publisher.publish.assert_awaited_once()

    async with session_factory() as session:
        repo = OutboxRepository(session)
        events = await session.execute(select(Outbox))
        rows = list(events.scalars().all())
        assert len(rows) == 1
        assert rows[0].status == OutboxStatus.SENT


@pytest.mark.asyncio
async def test_dispatcher_publish_failure_retries(
    session_factory: async_sessionmaker[AsyncSession],
    mock_publisher: AsyncMock,
) -> None:
    payment = build_payment()
    async with session_factory() as session:
        async with session.begin():
            session.add(payment)
            await session.flush()
            repo = OutboxRepository(session)
            await repo.create_event(
                event_type="payment.created",
                payload=build_outbox_event(payment).payload,
                payment_id=payment.id,
                correlation_id=str(payment.id),
            )

    mock_publisher.publish.side_effect = RuntimeError("broker down")
    dispatcher = OutboxDispatcher(session_factory, mock_publisher, batch_size=1)

    processed, backoff = await dispatcher._process_one()
    assert processed is True
    assert backoff == float(2**1)

    async with session_factory() as session:
        repo = OutboxRepository(session)
        pending = await repo.get_pending_events()
        assert len(pending) == 1
        assert pending[0].retry_count == 1


@pytest.mark.asyncio
async def test_dispatcher_malformed_payload_marks_failed(
    session_factory: async_sessionmaker[AsyncSession],
    mock_publisher: AsyncMock,
) -> None:
    async with session_factory() as session:
        async with session.begin():
            event = Outbox(
                id=uuid.uuid4(),
                event_type="payment.created",
                payload={"broken": True},
            )
            session.add(event)

    dispatcher = OutboxDispatcher(session_factory, mock_publisher, batch_size=1)
    processed, _ = await dispatcher._process_one()

    assert processed is True
    mock_publisher.publish.assert_not_awaited()

    async with session_factory() as session:
        repo = OutboxRepository(session)
        stored = await repo.get_by_id(event.id)
        assert stored is not None
        assert stored.status == OutboxStatus.FAILED


@pytest.mark.asyncio
async def test_dispatcher_permanent_failure_after_max_retries(
    session_factory: async_sessionmaker[AsyncSession],
    mock_publisher: AsyncMock,
) -> None:
    payment = build_payment()
    event_id = uuid.uuid4()
    async with session_factory() as session:
        async with session.begin():
            session.add(payment)
            await session.flush()
            event = build_outbox_event(payment, event_id=event_id, retry_count=MAX_RETRIES - 1)
            session.add(event)

    mock_publisher.publish.side_effect = RuntimeError("broker down")
    dispatcher = OutboxDispatcher(session_factory, mock_publisher, batch_size=1)
    await dispatcher._process_one()

    async with session_factory() as session:
        repo = OutboxRepository(session)
        stored = await repo.get_by_id(event_id)
        assert stored is not None
        assert stored.status == OutboxStatus.FAILED
        assert stored.retry_count == MAX_RETRIES


@pytest.mark.asyncio
async def test_dispatcher_publish_not_confirmed_does_not_mark_sent(
    session_factory: async_sessionmaker[AsyncSession],
    mock_publisher: AsyncMock,
) -> None:
    payment = build_payment()
    async with session_factory() as session:
        async with session.begin():
            session.add(payment)
            await session.flush()
            repo = OutboxRepository(session)
            await repo.create_event(
                event_type="payment.created",
                payload=build_outbox_event(payment).payload,
                payment_id=payment.id,
                correlation_id=str(payment.id),
            )

    mock_publisher.publish.side_effect = PublishNotConfirmedError("not confirmed")
    dispatcher = OutboxDispatcher(session_factory, mock_publisher, batch_size=1)
    processed, _ = await dispatcher._process_one()

    assert processed is True
    async with session_factory() as session:
        repo = OutboxRepository(session)
        events = await repo.get_pending_events()
        assert len(events) == 1
        assert events[0].status == OutboxStatus.PENDING


@pytest.mark.asyncio
async def test_dispatcher_no_pending_events(
    session_factory: async_sessionmaker[AsyncSession],
    mock_publisher: AsyncMock,
) -> None:
    dispatcher = OutboxDispatcher(session_factory, mock_publisher, batch_size=1)
    processed, backoff = await dispatcher._process_one()
    assert processed is False
    assert backoff == 0.0
