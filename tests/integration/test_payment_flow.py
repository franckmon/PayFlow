import asyncio
import uuid
from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.enums import Currency, OutboxStatus, PaymentStatus
from app.models.webhook_outbox import WebhookOutbox
from app.repositories.outbox_repository import OutboxRepository
from app.repositories.payment_repository import PaymentRepository
from app.services.payment_service import PaymentService
from app.services.trace_service import PaymentTraceService
from tests.factories import (
    DEFAULT_API_KEY_HASH,
    add_payment_with_outbox,
    build_outbox_event,
    build_payment,
)


@pytest.mark.asyncio
async def test_create_payment_persists_payment_and_outbox(db_session: AsyncSession) -> None:
    service = PaymentService(db_session)
    result = await service.create_payment(
        amount=Decimal("50.00"),
        currency=Currency.EUR,
        description="Integration payment",
        metadata={"order": "42"},
        webhook_url="https://example.com/hook",
        idempotency_key="integration-key-001",
        api_key_hash=DEFAULT_API_KEY_HASH,
        request_id="corr-001",
    )

    assert result.created is True
    assert result.payment.status == PaymentStatus.PENDING

    outbox_repo = OutboxRepository(db_session)
    events = await outbox_repo.get_pending_events()
    assert len(events) == 1
    assert events[0].payload["payment_id"] == str(result.payment.id)


@pytest.mark.asyncio
async def test_idempotency_returns_existing_payment(db_session: AsyncSession) -> None:
    service = PaymentService(db_session)
    first = await service.create_payment(
        amount=Decimal("10.00"),
        currency=Currency.USD,
        description="dup",
        metadata={},
        webhook_url="https://example.com/hook",
        idempotency_key="dup-key",
        api_key_hash=DEFAULT_API_KEY_HASH,
    )
    second = await service.create_payment(
        amount=Decimal("10.00"),
        currency=Currency.USD,
        description="dup",
        metadata={},
        webhook_url="https://example.com/hook",
        idempotency_key="dup-key",
        api_key_hash=DEFAULT_API_KEY_HASH,
    )

    assert first.created is True
    assert second.created is False
    assert first.payment.id == second.payment.id

    outbox_repo = OutboxRepository(db_session)
    events = await outbox_repo.get_pending_events()
    assert len(events) == 1


@pytest.mark.asyncio
async def test_concurrent_idempotency_creates_single_record(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async def create_once() -> uuid.UUID:
        async with session_factory() as session:
            service = PaymentService(session)
            result = await service.create_payment(
                amount=Decimal("25.00"),
                currency=Currency.USD,
                description="race",
                metadata={},
                webhook_url="https://example.com/hook",
                idempotency_key="race-key",
                api_key_hash=DEFAULT_API_KEY_HASH,
            )
            return result.payment.id

    ids = await asyncio.gather(*(create_once() for _ in range(5)))
    assert len(set(ids)) == 1

    async with session_factory() as session:
        repo = OutboxRepository(session)
        events = await repo.get_pending_events(limit=10)
        assert len(events) == 1


@pytest.mark.asyncio
async def test_payment_repository_transition(db_session: AsyncSession) -> None:
    payment = build_payment()
    db_session.add(payment)
    await db_session.commit()

    repo = PaymentRepository(db_session)
    updated, changed = await repo.transition_payment_status(
        payment.id,
        PaymentStatus.SUCCEEDED,
    )
    assert changed is True
    assert updated is not None
    assert updated.status == PaymentStatus.SUCCEEDED

    _, changed_again = await repo.transition_payment_status(
        payment.id,
        PaymentStatus.FAILED,
    )
    assert changed_again is False


@pytest.mark.asyncio
async def test_outbox_repository_lock_skip_locked(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    payment = build_payment()
    async with session_factory() as session:
        async with session.begin():
            await add_payment_with_outbox(session, payment)

    async with session_factory() as session:
        async with session.begin():
            repo = OutboxRepository(session)
            locked = await repo.lock_dispatchable_events(limit=1)
            assert len(locked) == 1
            await repo.mark_as_processing(locked[0])

    async with session_factory() as session:
        async with session.begin():
            repo = OutboxRepository(session)
            second_lock = await repo.lock_dispatchable_events(limit=1)
            assert second_lock == []

    async with session_factory() as session:
        repo = OutboxRepository(session)
        counts = await repo.count_by_status()
        assert counts["processing"] == 1


@pytest.mark.asyncio
async def test_trace_service_stages(db_session: AsyncSession) -> None:
    payment = build_payment(status=PaymentStatus.SUCCEEDED)
    event = build_outbox_event(payment, status=OutboxStatus.SENT, correlation_id="corr-trace")
    webhook_event = WebhookOutbox(
        payment_id=payment.id,
        payment_status=PaymentStatus.SUCCEEDED,
        webhook_url=payment.webhook_url,
        payload={"payment_id": str(payment.id), "status": "succeeded"},
        status=OutboxStatus.SENT,
    )
    db_session.add(payment)
    await db_session.flush()
    db_session.add(event)
    db_session.add(webhook_event)
    await db_session.commit()

    trace = await PaymentTraceService(db_session).get_payment_trace(payment.id)
    assert trace["correlation_id"] == "corr-trace"
    assert trace["trace_complete"] is True
    assert trace["stages"]["outbox_published"] is True
    assert trace["stages"]["webhook_delivered"] is True


@pytest.mark.asyncio
async def test_trace_service_missing_payment(db_session: AsyncSession) -> None:
    trace = await PaymentTraceService(db_session).get_payment_trace(uuid.uuid4())
    assert trace["trace_complete"] is False
    assert trace["payment_status"] is None
