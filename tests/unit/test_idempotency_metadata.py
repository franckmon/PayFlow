import pytest

from app.enums import Currency
from app.services.idempotency import IdempotencyConflictError, assert_idempotent_request_matches
from tests.factories import build_payment


def test_metadata_deep_compare_ignores_key_order() -> None:
    payment = build_payment(metadata={"b": 2, "a": 1})
    assert_idempotent_request_matches(
        payment,
        amount=payment.amount,
        currency=payment.currency,
        webhook_url=payment.webhook_url,
        description=payment.description,
        metadata={"a": 1, "b": 2},
    )


def test_metadata_mismatch_raises() -> None:
    payment = build_payment(metadata={"order": "1"})
    with pytest.raises(IdempotencyConflictError):
        assert_idempotent_request_matches(
            payment,
            amount=payment.amount,
            currency=Currency.USD,
            webhook_url=payment.webhook_url,
            description=payment.description,
            metadata={"order": "2"},
        )
