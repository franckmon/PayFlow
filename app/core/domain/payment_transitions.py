from app.enums import PaymentStatus

TERMINAL_PAYMENT_STATUSES = frozenset(
    {PaymentStatus.SUCCEEDED, PaymentStatus.FAILED},
)

ALLOWED_PAYMENT_TRANSITIONS: dict[PaymentStatus, frozenset[PaymentStatus]] = {
    PaymentStatus.PENDING: frozenset({PaymentStatus.SUCCEEDED, PaymentStatus.FAILED}),
}


class InvalidStateTransitionError(Exception):
    pass


def validate_payment_transition(
    current: PaymentStatus,
    target: PaymentStatus,
) -> None:
    allowed = ALLOWED_PAYMENT_TRANSITIONS.get(current, frozenset())
    if target not in allowed:
        raise InvalidStateTransitionError(
            f"transition {current.value} -> {target.value} is not allowed",
        )
