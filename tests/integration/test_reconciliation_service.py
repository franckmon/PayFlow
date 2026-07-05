from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.enums import OutboxStatus, PaymentStatus
from app.repositories.outbox_repository import OutboxRepository
from app.repositories.webhook_outbox_repository import WebhookOutboxRepository
from app.services.payment_gateway import MockPaymentGateway
from app.services.reconciliation_service import ReconciliationService
from app.services.webhook_service import WebhookService
from tests.factories import build_outbox_event, build_payment


@pytest.mark.asyncio
async def test_reconciliation_retries_ambiguous_payment(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    from datetime import UTC, datetime

    payment = build_payment()
    payment.ambiguous_since = datetime.now(UTC)
    async with session_factory() as session:
        async with session.begin():
            session.add(payment)
            await session.flush()
            repo = OutboxRepository(session)
            event = build_outbox_event(payment)
            created = await repo.create_event(
                event_type=event.event_type,
                payload=event.payload,
                payment_id=payment.id,
                correlation_id=str(payment.id),
            )
            await repo.mark_as_sent_entity(created)

    async with session_factory() as session:
        service = ReconciliationService(
            session,
            MockPaymentGateway(status=PaymentStatus.SUCCEEDED),
            stale_pending_seconds=1,
            batch_size=5,
        )
        candidates = await service.list_payment_candidates()
        assert payment.id in candidates
        with patch.object(WebhookService, "deliver", new=AsyncMock(return_value=True)):
            assert await service.retry_payment(payment.id) is True

    async with session_factory() as session:
        from app.repositories.payment_repository import PaymentRepository

        stored = await PaymentRepository(session).get_payment_by_id(payment.id)
        assert stored is not None
        assert stored.status == PaymentStatus.SUCCEEDED
        assert stored.ambiguous_since is None


@pytest.mark.asyncio
async def test_reconciliation_skips_poisoned_payment(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    payment = build_payment()
    payment.reconciliation_poisoned = True
    async with session_factory() as session:
        async with session.begin():
            session.add(payment)

    async with session_factory() as session:
        service = ReconciliationService(
            session,
            MockPaymentGateway(),
            stale_pending_seconds=1,
            batch_size=5,
        )
        assert await service.retry_payment(payment.id) is False


@pytest.mark.asyncio
async def test_reconciliation_marks_poison_after_max_attempts(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services.payment_processor import PaymentProcessor

    monkeypatch.setenv("RECONCILIATION_MAX_RETRY_ATTEMPTS", "1")
    get_settings.cache_clear()

    payment = build_payment()
    async with session_factory() as session:
        async with session.begin():
            session.add(payment)

    async def fail_process(_payment_id, *, correlation_id=None):
        raise RuntimeError("processing failed")

    monkeypatch.setattr(PaymentProcessor, "process", fail_process)

    async with session_factory() as session:
        service = ReconciliationService(
            session,
            MockPaymentGateway(),
            stale_pending_seconds=1,
            batch_size=5,
        )
        assert await service.retry_payment(payment.id) is False

    async with session_factory() as session:
        from app.repositories.payment_repository import PaymentRepository

        stored = await PaymentRepository(session).get_payment_by_id(payment.id)
        assert stored is not None
        assert stored.reconciliation_poisoned is True

    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_reconciliation_ambiguous_does_not_poison(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import UTC, datetime

    from app.services.payment_processor import AmbiguousPaymentError, PaymentProcessor

    monkeypatch.setenv("RECONCILIATION_MAX_RETRY_ATTEMPTS", "5")
    get_settings.cache_clear()

    payment = build_payment()
    payment.ambiguous_since = datetime.now(UTC)
    async with session_factory() as session:
        async with session.begin():
            session.add(payment)

    async def raise_ambiguous(_payment_id, *, correlation_id=None):
        raise AmbiguousPaymentError("still ambiguous")

    monkeypatch.setattr(PaymentProcessor, "process", raise_ambiguous)

    async with session_factory() as session:
        service = ReconciliationService(
            session,
            MockPaymentGateway(),
            stale_pending_seconds=1,
            batch_size=5,
            max_retry_attempts=5,
        )
        assert await service.retry_payment(payment.id) is False

    async with session_factory() as session:
        from app.repositories.payment_repository import PaymentRepository

        stored = await PaymentRepository(session).get_payment_by_id(payment.id)
        assert stored is not None
        assert stored.reconciliation_poisoned is False
        assert stored.reconciliation_attempts == 1

    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_reconciliation_recovers_failed_webhook_outbox(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    payment = build_payment(status=PaymentStatus.SUCCEEDED)
    async with session_factory() as session:
        async with session.begin():
            session.add(payment)
            repo = WebhookOutboxRepository(session)
            webhook = await repo.enqueue(
                payment=payment,
                payment_status=PaymentStatus.SUCCEEDED,
            )
            assert webhook is not None
            await repo.mark_as_failed(webhook, error="timeout")

    async with session_factory() as session:
        async with session.begin():
            service = ReconciliationService(
                session,
                MockPaymentGateway(),
                stale_pending_seconds=300,
                batch_size=5,
            )
            recovered = await service.recover_failed_webhooks(cooldown_seconds=0)
            assert recovered == 1

    async with session_factory() as session:
        repo = WebhookOutboxRepository(session)
        events = await repo.get_by_payment_id(payment.id)
        assert events[0].status == OutboxStatus.PENDING
