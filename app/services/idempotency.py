import json
from decimal import Decimal
from typing import Any

from app.enums import Currency
from app.models.payment import Payment


class IdempotencyConflictError(Exception):
    pass


def _metadata_equal(left: dict[str, Any], right: dict[str, Any]) -> bool:
    return json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)


def assert_idempotent_request_matches(
    existing: Payment,
    *,
    amount: Decimal,
    currency: Currency,
    webhook_url: str,
    description: str,
    metadata: dict[str, Any],
) -> None:
    """Verify a retried request matches the stored payment."""
    if (
        existing.amount != amount
        or existing.currency != currency
        or existing.webhook_url != webhook_url
        or existing.description != description
        or not _metadata_equal(existing.payment_metadata, metadata)
    ):
        raise IdempotencyConflictError(
            "Idempotency key reused with different payment parameters",
        )
