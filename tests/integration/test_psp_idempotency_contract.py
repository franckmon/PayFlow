from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.enums import PaymentStatus
from app.extras.psp_gateway import IdempotentPspStubGateway
from app.services.payment_processor import PaymentProcessor
from app.services.webhook_service import WebhookService
from tests.factories import build_payment


@pytest.mark.asyncio
async def test_idempotent_psp_stub_single_financial_charge_per_key() -> None:
    gateway = IdempotentPspStubGateway()
    payment = build_payment()

    first = await gateway.charge(payment)
    second = await gateway.charge(payment)

    assert first.status == PaymentStatus.SUCCEEDED
    assert second.status == PaymentStatus.SUCCEEDED
    assert gateway.api_call_count == 2
    assert gateway.financial_charge_count == 1


@pytest.mark.asyncio
async def test_processor_with_idempotent_psp_stub_charges_once(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payment = build_payment()
    async with session_factory() as session:
        session.add(payment)
        await session.commit()

    gateway = IdempotentPspStubGateway()

    async with session_factory() as session:
        processor = PaymentProcessor(session, gateway)
        monkeypatch.setattr(WebhookService, "deliver", AsyncMock(return_value=True))
        await processor.process(payment.id)

    async with session_factory() as session:
        processor = PaymentProcessor(session, gateway)
        result = await processor.process(payment.id)
        assert result.skipped is True

    assert gateway.financial_charge_count == 1
    assert gateway.api_call_count == 1
