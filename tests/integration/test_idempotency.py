from decimal import Decimal
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.enums import Currency
from app.services.idempotency import IdempotencyConflictError, assert_idempotent_request_matches
from app.services.payment_service import PaymentService
from tests.factories import DEFAULT_API_KEY_HASH, build_payment


def test_idempotency_mismatch_raises() -> None:
    payment = build_payment(amount=Decimal("10.00"), currency=Currency.USD)
    with pytest.raises(IdempotencyConflictError):
        assert_idempotent_request_matches(
            payment,
            amount=Decimal("20.00"),
            currency=Currency.USD,
            webhook_url=payment.webhook_url,
            description=payment.description,
            metadata=payment.payment_metadata,
        )


def test_idempotency_metadata_mismatch_raises() -> None:
    payment = build_payment(metadata={"order": "1"})
    with pytest.raises(IdempotencyConflictError):
        assert_idempotent_request_matches(
            payment,
            amount=payment.amount,
            currency=payment.currency,
            webhook_url=payment.webhook_url,
            description=payment.description,
            metadata={"order": "2"},
        )


@pytest.mark.asyncio
async def test_create_payment_idempotency_conflict_on_hit(db_session: AsyncSession) -> None:
    existing = build_payment(
        idempotency_key="conflict-key",
        amount=Decimal("10.00"),
        webhook_url="https://example.com/a",
    )
    db_session.add(existing)
    await db_session.commit()

    service = PaymentService(db_session)
    with pytest.raises(IdempotencyConflictError):
        await service.create_payment(
            amount=Decimal("99.00"),
            currency=Currency.USD,
            description="conflict",
            metadata={},
            webhook_url="https://example.com/a",
            idempotency_key="conflict-key",
            api_key_hash=DEFAULT_API_KEY_HASH,
        )


@pytest.mark.asyncio
async def test_create_payment_idempotency_conflict_on_race(db_session: AsyncSession) -> None:
    existing = build_payment(
        idempotency_key="race-conflict",
        amount=Decimal("5.00"),
    )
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
            new=AsyncMock(
                side_effect=__import__(
                    "sqlalchemy.exc", fromlist=["IntegrityError"]
                ).IntegrityError("x", {}, Exception())
            ),
        ),
        patch.object(db_session, "rollback", new=AsyncMock()),
    ):
        with pytest.raises(IdempotencyConflictError):
            await service.create_payment(
                amount=Decimal("50.00"),
                currency=Currency.USD,
                description="race",
                metadata={},
                webhook_url="https://example.com/other",
                idempotency_key="race-conflict",
                api_key_hash=DEFAULT_API_KEY_HASH,
            )
