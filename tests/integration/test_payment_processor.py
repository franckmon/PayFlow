import uuid
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.enums import PaymentStatus
from app.services.payment_gateway import MockPaymentGateway
from app.services.payment_processor import PaymentNotFoundError, PaymentProcessor
from app.services.webhook_service import WebhookService
from tests.factories import build_payment


@pytest.mark.asyncio
async def test_process_payment_not_found(db_session: AsyncSession) -> None:
    processor = PaymentProcessor(db_session, MockPaymentGateway())
    with pytest.raises(PaymentNotFoundError):
        await processor.process(uuid.uuid4())


@pytest.mark.asyncio
async def test_process_skips_terminal_payment(db_session: AsyncSession) -> None:
    payment = build_payment(status=PaymentStatus.SUCCEEDED)
    db_session.add(payment)
    await db_session.commit()

    processor = PaymentProcessor(db_session, MockPaymentGateway())
    result = await processor.process(payment.id)

    assert result.skipped is True
    assert result.status_changed is False
    assert result.webhook_delivered is False


@pytest.mark.asyncio
async def test_process_success_path(
    db_session: AsyncSession,
) -> None:
    payment = build_payment()
    db_session.add(payment)
    await db_session.commit()

    processor = PaymentProcessor(
        db_session,
        MockPaymentGateway(status=PaymentStatus.SUCCEEDED),
    )
    with patch.object(WebhookService, "deliver", new=AsyncMock(return_value=True)):
        result = await processor.process(payment.id, correlation_id="corr-success")

    assert result.status_changed is True
    assert result.webhook_delivered is True
    assert result.payment.status == PaymentStatus.SUCCEEDED


@pytest.mark.asyncio
async def test_process_failure_path(
    db_session: AsyncSession,
) -> None:
    payment = build_payment()
    db_session.add(payment)
    await db_session.commit()

    processor = PaymentProcessor(
        db_session,
        MockPaymentGateway(status=PaymentStatus.FAILED),
    )
    with patch.object(WebhookService, "deliver", new=AsyncMock(return_value=True)):
        result = await processor.process(payment.id)

    assert result.status_changed is True
    assert result.webhook_delivered is True
    assert result.payment.status == PaymentStatus.FAILED


@pytest.mark.asyncio
async def test_process_race_returns_skipped(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    payment = build_payment()
    async with session_factory() as session:
        session.add(payment)
        await session.commit()

    async with session_factory() as session:
        processor = PaymentProcessor(session, MockPaymentGateway())
        with patch.object(
            processor._payment_repo,
            "transition_payment_status",
            new=AsyncMock(return_value=(payment, False)),
        ):
            result = await processor.process(payment.id)

    assert result.skipped is True
    assert result.status_changed is False


@pytest.mark.asyncio
async def test_process_terminal_recreates_missing_webhook(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PORTFOLIO_EXTENSIONS_ENABLED", "true")
    monkeypatch.setenv("WEBHOOK_OUTBOX_ENABLED", "true")
    get_settings.cache_clear()

    payment = build_payment(status=PaymentStatus.SUCCEEDED)
    async with session_factory() as session:
        session.add(payment)
        await session.commit()

    async with session_factory() as session:
        processor = PaymentProcessor(session, MockPaymentGateway())
        result = await processor.process(payment.id, correlation_id="corr-recover")

    assert result.skipped is True
    assert result.webhook_delivered is True

    async with session_factory() as session:
        from app.repositories.webhook_outbox_repository import WebhookOutboxRepository

        events = await WebhookOutboxRepository(session).get_by_payment_id(payment.id)
        assert len(events) == 1
        assert events[0].payload["correlation_id"] == "corr-recover"

    get_settings.cache_clear()
