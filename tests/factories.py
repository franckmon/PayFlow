import os
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security.api_key import hash_api_key
from app.enums import Currency, OutboxStatus, PaymentStatus
from app.models.outbox import Outbox
from app.models.payment import Payment
from tests.support.secrets import TEST_API_KEY

DEFAULT_API_KEY_HASH = hash_api_key(os.environ.get("API_KEY", TEST_API_KEY))


def build_payment(
    *,
    payment_id: uuid.UUID | None = None,
    amount: Decimal = Decimal("100.00"),
    currency: Currency = Currency.USD,
    description: str = "Test payment",
    metadata: dict[str, Any] | None = None,
    status: PaymentStatus = PaymentStatus.PENDING,
    idempotency_key: str | None = None,
    api_key_hash: str = DEFAULT_API_KEY_HASH,
    webhook_url: str = "https://example.com/webhook",
) -> Payment:
    now = datetime.now(UTC)
    return Payment(
        id=payment_id or uuid.uuid4(),
        amount=amount,
        currency=currency,
        description=description,
        payment_metadata=metadata if metadata is not None else {"order": "1"},
        status=status,
        idempotency_key=idempotency_key or f"idem-{uuid.uuid4()}",
        api_key_hash=api_key_hash,
        webhook_url=webhook_url,
        created_at=now,
        updated_at=now,
    )


def build_outbox_event(
    payment: Payment,
    *,
    event_id: uuid.UUID | None = None,
    status: OutboxStatus = OutboxStatus.PENDING,
    retry_count: int = 0,
    correlation_id: str | None = None,
) -> Outbox:
    now = datetime.now(UTC)
    corr = correlation_id or str(payment.id)
    return Outbox(
        id=event_id or uuid.uuid4(),
        payment_id=payment.id,
        correlation_id=corr,
        event_type="payment.created",
        payload=build_outbox_payload(payment, correlation_id=corr),
        status=status,
        retry_count=retry_count,
        created_at=now,
        updated_at=now,
    )


def build_outbox_payload(payment: Payment, *, correlation_id: str | None = None) -> dict[str, Any]:
    corr = correlation_id or str(payment.id)
    return {
        "payment_id": str(payment.id),
        "correlation_id": corr,
        "amount": str(payment.amount),
        "currency": payment.currency.value,
        "description": payment.description,
        "metadata": payment.payment_metadata,
        "status": payment.status.value,
        "idempotency_key": payment.idempotency_key,
        "webhook_url": payment.webhook_url,
        "created_at": payment.created_at.isoformat(),
    }


async def add_payment_with_outbox(
    session: AsyncSession,
    payment: Payment,
    *,
    event_id: uuid.UUID | None = None,
    status: OutboxStatus = OutboxStatus.PENDING,
    retry_count: int = 0,
    correlation_id: str | None = None,
) -> Outbox:
    session.add(payment)
    await session.flush()
    event = build_outbox_event(
        payment,
        event_id=event_id,
        status=status,
        retry_count=retry_count,
        correlation_id=correlation_id,
    )
    session.add(event)
    return event


def build_rabbitmq_payload(
    payment: Payment,
    *,
    correlation_id: str | None = None,
) -> dict[str, Any]:
    return {
        "event_type": "payment.created",
        "payment_id": str(payment.id),
        "correlation_id": correlation_id or str(payment.id),
        "amount": str(payment.amount),
        "currency": payment.currency.value,
        "status": payment.status.value,
        "created_at": payment.created_at.isoformat(),
    }
