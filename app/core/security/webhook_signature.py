import hashlib
import hmac
import json
from decimal import Decimal
from typing import Any

from app.core.domain.money import serialize_amount

SIGNATURE_HEADER = "X-PayFlow-Signature"


def build_signed_payload(
    *,
    event_id: str,
    payment_id: str,
    status: str,
    amount: Decimal | str,
    currency: str,
    correlation_id: str | None = None,
) -> dict[str, Any]:
    """Build the canonical webhook JSON payload prior to signing."""
    payload: dict[str, Any] = {
        "event_id": event_id,
        "payment_id": payment_id,
        "status": status,
        "amount": serialize_amount(amount),
        "currency": currency,
    }
    if correlation_id is not None:
        payload["correlation_id"] = correlation_id
    return payload


def canonical_payload_bytes(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sign_webhook_payload(payload: dict[str, Any], secret: str) -> str:
    """Compute HMAC-SHA256 hex digest for a webhook payload."""
    digest = hmac.new(
        secret.encode("utf-8"),
        canonical_payload_bytes(payload),
        hashlib.sha256,
    )
    return digest.hexdigest()


def verify_webhook_signature(payload: dict[str, Any], secret: str, signature: str) -> bool:
    """Verify webhook HMAC using timing-safe comparison."""
    expected = sign_webhook_payload(payload, secret)
    return hmac.compare_digest(expected, signature)
