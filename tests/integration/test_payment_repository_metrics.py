from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.enums import PaymentStatus
from app.repositories.payment_repository import PaymentRepository
from tests.factories import build_payment


@pytest.mark.asyncio
async def test_get_pending_metrics_aggregates_in_sql(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    now = datetime.now(UTC)
    stale = build_payment(status=PaymentStatus.PENDING)
    stale.updated_at = now - timedelta(seconds=600)
    stale.created_at = now - timedelta(seconds=900)

    ambiguous = build_payment(status=PaymentStatus.PENDING)
    ambiguous.ambiguous_since = now - timedelta(seconds=120)
    ambiguous.updated_at = now - timedelta(seconds=60)
    ambiguous.created_at = now - timedelta(seconds=300)

    async with session_factory() as session:
        async with session.begin():
            session.add(stale)
            session.add(ambiguous)

    async with session_factory() as session:
        metrics = await PaymentRepository(session).get_pending_metrics(stale_seconds=300.0)

    assert metrics["pending_count"] == 2
    assert metrics["pending_stale_count"] == 1
    assert metrics["ambiguous_count"] == 1
    assert metrics["reconciliation_poisoned_count"] == 0
    assert metrics["pending_max_age_seconds"] >= 890.0
