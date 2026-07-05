import asyncio

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.outbox import Outbox
from app.services.payment_service import PaymentService
from tests.factories import build_payment


@pytest.mark.asyncio
async def test_concurrent_ensure_outbox_event_single_row(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    payment = build_payment()
    async with session_factory() as session:
        session.add(payment)
        await session.commit()

    async def ensure_once() -> None:
        async with session_factory() as session:
            service = PaymentService(session)
            await service._ensure_outbox_event(payment, "corr-race")

    await asyncio.gather(*(ensure_once() for _ in range(10)))

    async with session_factory() as session:
        result = await session.execute(
            select(func.count())
            .select_from(Outbox)
            .where(
                Outbox.payment_id == payment.id,
                Outbox.event_type == "payment.created",
            ),
        )
        assert result.scalar_one() == 1
