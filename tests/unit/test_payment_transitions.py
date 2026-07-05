import pytest

from app.core.domain.payment_transitions import (
    TERMINAL_PAYMENT_STATUSES,
    InvalidStateTransitionError,
    validate_payment_transition,
)
from app.enums import PaymentStatus


def test_pending_to_succeeded_allowed() -> None:
    validate_payment_transition(PaymentStatus.PENDING, PaymentStatus.SUCCEEDED)


def test_pending_to_failed_allowed() -> None:
    validate_payment_transition(PaymentStatus.PENDING, PaymentStatus.FAILED)


def test_terminal_statuses() -> None:
    assert PaymentStatus.SUCCEEDED in TERMINAL_PAYMENT_STATUSES
    assert PaymentStatus.FAILED in TERMINAL_PAYMENT_STATUSES
    assert PaymentStatus.PENDING not in TERMINAL_PAYMENT_STATUSES


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (PaymentStatus.SUCCEEDED, PaymentStatus.FAILED),
        (PaymentStatus.FAILED, PaymentStatus.SUCCEEDED),
        (PaymentStatus.SUCCEEDED, PaymentStatus.PENDING),
    ],
)
def test_invalid_transitions_raise(
    current: PaymentStatus,
    target: PaymentStatus,
) -> None:
    with pytest.raises(InvalidStateTransitionError):
        validate_payment_transition(current, target)
