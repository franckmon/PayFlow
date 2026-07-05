import uuid
from decimal import Decimal
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.enums import Currency
from app.services.payment_service import PaymentService
from tests.factories import DEFAULT_API_KEY_HASH, build_payment


@pytest.mark.asyncio
async def test_create_payment_sqlalchemy_error_rolls_back(db_session: AsyncSession) -> None:
    service = PaymentService(db_session)
    with patch.object(
        db_session,
        "commit",
        new=AsyncMock(side_effect=SQLAlchemyError("db error")),
    ):
        with pytest.raises(SQLAlchemyError):
            await service.create_payment(
                amount=Decimal("1.00"),
                currency=Currency.USD,
                description="fail",
                metadata={},
                webhook_url="https://example.com/hook",
                idempotency_key="sqlalchemy-fail",
                api_key_hash=DEFAULT_API_KEY_HASH,
            )


@pytest.mark.asyncio
async def test_create_payment_integrity_error_race_recovery(
    db_session: AsyncSession,
) -> None:
    existing = build_payment(
        idempotency_key="race-integrity",
        amount=Decimal("1.00"),
        webhook_url="https://example.com/webhook",
        description="race",
        metadata={},
    )
    db_session.add(existing)
    await db_session.commit()
    service = PaymentService(db_session)

    with (
        patch.object(
            service._payment_repo,
            "get_payment_by_idempotency_key",
            new=AsyncMock(side_effect=[None, existing]),
        ),
        patch.object(
            service._payment_repo,
            "create_payment",
            new=AsyncMock(side_effect=IntegrityError("insert", {}, Exception())),
        ),
        patch.object(db_session, "rollback", new=AsyncMock()),
    ):
        result = await service.create_payment(
            amount=Decimal("1.00"),
            currency=Currency.USD,
            description="race",
            metadata={},
            webhook_url="https://example.com/webhook",
            idempotency_key="race-integrity",
            api_key_hash=DEFAULT_API_KEY_HASH,
        )

    assert result.created is False
    assert result.payment.id == existing.id


@pytest.mark.asyncio
async def test_get_payment_returns_none(db_session: AsyncSession) -> None:
    service = PaymentService(db_session)
    assert await service.get_payment(uuid.uuid4(), api_key_hash=DEFAULT_API_KEY_HASH) is None
