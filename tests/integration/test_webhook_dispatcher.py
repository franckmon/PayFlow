import uuid
from unittest.mock import AsyncMock

import pytest
import respx
from httpx import Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.enums import OutboxStatus, PaymentStatus
from app.models.webhook_outbox import WebhookOutbox
from app.repositories.webhook_outbox_repository import WebhookOutboxRepository
from app.workers.webhook_dispatcher import WebhookDispatcher
from tests.factories import build_payment


@pytest.mark.asyncio
async def test_webhook_dispatcher_delivers_and_marks_sent(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    payment = build_payment(status=PaymentStatus.SUCCEEDED)
    async with session_factory() as session:
        async with session.begin():
            session.add(payment)
            await session.flush()
            repo = WebhookOutboxRepository(session)
            await repo.enqueue(payment=payment, payment_status=PaymentStatus.SUCCEEDED)

    dispatcher = WebhookDispatcher(session_factory, webhook_timeout_seconds=1.0)
    with respx.mock:
        respx.post(payment.webhook_url).mock(return_value=Response(200))
        processed, _ = await dispatcher._process_one()

    assert processed is True
    async with session_factory() as session:
        events = await WebhookOutboxRepository(session).get_by_payment_id(payment.id)
        assert events[0].status == OutboxStatus.SENT
        assert events[0].delivered_at is not None


@pytest.mark.asyncio
async def test_webhook_dispatcher_retries_on_failure(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payment = build_payment(status=PaymentStatus.SUCCEEDED)
    event_id = uuid.uuid4()
    async with session_factory() as session:
        async with session.begin():
            session.add(payment)
            await session.flush()
            event = WebhookOutbox(
                id=event_id,
                payment_id=payment.id,
                payment_status=PaymentStatus.SUCCEEDED,
                webhook_url=payment.webhook_url,
                payload={"payment_id": str(payment.id), "status": "succeeded"},
            )
            session.add(event)

    dispatcher = WebhookDispatcher(session_factory, webhook_timeout_seconds=1.0)
    monkeypatch.setattr(
        "app.workers.webhook_dispatcher.WebhookService.deliver_payload",
        AsyncMock(return_value=False),
    )
    processed, backoff = await dispatcher._process_one()
    assert processed is True
    assert backoff > 0

    async with session_factory() as session:
        stored = await WebhookOutboxRepository(session).get_by_payment_id(payment.id)
        assert stored[0].status == OutboxStatus.PENDING
        assert stored[0].retry_count == 1


@pytest.mark.asyncio
async def test_outbox_failed_recovery(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    from app.models.outbox import Outbox
    from app.repositories.outbox_repository import OutboxRepository
    from tests.factories import add_payment_with_outbox

    payment = build_payment()
    async with session_factory() as session:
        async with session.begin():
            event = await add_payment_with_outbox(
                session,
                payment,
                status=OutboxStatus.FAILED,
            )

    async with session_factory() as session:
        async with session.begin():
            recovered = await OutboxRepository(session).recover_failed_events(
                limit=10,
                cooldown_seconds=0,
            )
    assert recovered == 1

    async with session_factory() as session:
        stmt = select(Outbox).where(Outbox.id == event.id)
        result = await session.execute(stmt)
        assert result.scalar_one().status == OutboxStatus.PENDING
