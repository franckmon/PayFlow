import asyncio
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.enums import PaymentStatus
from app.extras.psp_gateway import TrackingPaymentGateway
from app.services.payment_processor import PaymentProcessor
from app.services.webhook_service import WebhookService
from tests.factories import build_payment


@pytest.mark.asyncio
async def test_concurrent_process_single_psp_charge(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(WebhookService, "deliver", AsyncMock(return_value=True))
    payment = build_payment()
    gateway = TrackingPaymentGateway(status=PaymentStatus.SUCCEEDED)
    async with session_factory() as session:
        session.add(payment)
        await session.commit()

    async def process_once() -> None:
        async with session_factory() as session:
            processor = PaymentProcessor(session, gateway)
            await processor.process(payment.id)

    await asyncio.gather(*(process_once() for _ in range(5)))

    assert gateway.charge_count(payment.id) == 1


@pytest.mark.asyncio
async def test_retry_after_terminal_does_not_charge_again(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(WebhookService, "deliver", AsyncMock(return_value=True))
    payment = build_payment()
    gateway = TrackingPaymentGateway(status=PaymentStatus.SUCCEEDED)
    async with session_factory() as session:
        session.add(payment)
        await session.commit()

    async with session_factory() as session:
        processor = PaymentProcessor(session, gateway)
        await processor.process(payment.id)

    async with session_factory() as session:
        processor = PaymentProcessor(session, gateway)
        await processor.process(payment.id)

    assert gateway.charge_count(payment.id) == 1
