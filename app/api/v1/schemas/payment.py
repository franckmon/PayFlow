import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator, model_validator

from app.core.config import get_settings
from app.core.security.ssrf import UnsafeWebhookUrlError, validate_webhook_url
from app.core.validation.metadata import ensure_metadata_json_serializable
from app.enums import Currency, PaymentStatus
from app.models.payment import Payment


class PaymentCreateRequest(BaseModel):
    """Request body for creating a new payment."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "amount": "100.50",
                    "currency": "USD",
                    "description": "Order #12345",
                    "metadata": {"order_id": "12345"},
                    "webhook_url": "https://merchant.example.com/webhooks/payflow",
                }
            ]
        }
    )

    amount: Decimal = Field(gt=0, description="Payment amount (decimal string, e.g. '100.50')")
    currency: Currency = Field(description="ISO currency code: RUB, USD, or EUR")
    description: str = Field(
        min_length=1,
        max_length=1024,
        description="Human-readable description",
    )
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        description="Optional JSON metadata (max depth 3)",
    )
    webhook_url: HttpUrl = Field(description="HTTPS URL for payment status webhooks")

    @field_validator("webhook_url")
    @classmethod
    def validate_webhook_url_ssrf(cls, value: HttpUrl) -> HttpUrl:
        settings = get_settings()
        try:
            validate_webhook_url(
                str(value),
                require_https=settings.is_production,
            )
        except UnsafeWebhookUrlError as exc:
            raise ValueError(str(exc)) from exc
        return value

    @model_validator(mode="after")
    def validate_webhook_allowlist(self) -> "PaymentCreateRequest":
        settings = get_settings()
        allowed = settings.WEBHOOK_ALLOWED_DOMAINS.strip()
        if not allowed:
            return self

        allowed_domains = frozenset(
            domain.strip().lower() for domain in allowed.split(",") if domain.strip()
        )
        try:
            validate_webhook_url(
                str(self.webhook_url),
                allowed_domains=allowed_domains,
                require_https=settings.is_production,
            )
        except UnsafeWebhookUrlError as exc:
            raise ValueError(str(exc)) from exc
        return self

    @field_validator("metadata")
    @classmethod
    def validate_metadata(cls, value: dict[str, Any]) -> dict[str, Any]:
        return ensure_metadata_json_serializable(value)


class PaymentCreateResponse(BaseModel):
    """Response after payment creation or idempotent replay."""

    model_config = ConfigDict(
        from_attributes=True,
        json_schema_extra={
            "examples": [
                {
                    "payment_id": "550e8400-e29b-41d4-a716-446655440000",
                    "status": "pending",
                    "created_at": "2026-06-30T12:00:00+00:00",
                }
            ]
        },
    )

    payment_id: uuid.UUID = Field(description="Unique payment identifier")
    status: PaymentStatus = Field(description="Current payment status")
    created_at: datetime = Field(description="Payment creation timestamp (UTC)")

    @classmethod
    def from_payment(cls, payment: Payment) -> "PaymentCreateResponse":
        return cls(
            payment_id=payment.id,
            status=payment.status,
            created_at=payment.created_at,
        )


class PaymentResponse(BaseModel):
    """Payment resource for business API (no internal delivery fields)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    amount: Decimal
    currency: Currency
    description: str
    metadata: dict[str, Any]
    status: PaymentStatus
    created_at: datetime
    updated_at: datetime
    processed_at: datetime | None = Field(
        default=None,
        description="Timestamp when payment processing completed (succeeded or failed)",
    )

    @classmethod
    def from_payment(cls, payment: Payment) -> "PaymentResponse":
        return cls(
            id=payment.id,
            amount=payment.amount,
            currency=payment.currency,
            description=payment.description,
            metadata=payment.payment_metadata,
            status=payment.status,
            created_at=payment.created_at,
            updated_at=payment.updated_at,
            processed_at=payment.processed_at,
        )
