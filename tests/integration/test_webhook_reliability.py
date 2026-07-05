import uuid
from datetime import UTC, datetime, timedelta

import pytest
import respx
from httpx import Response
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.enums import OutboxStatus, PaymentStatus
from app.models.webhook_outbox import WebhookOutbox
from app.workers.webhook_dispatcher import WebhookDispatcher
from tests.factories import build_payment


@respx.mock
@pytest.mark.asyncio
async def test_webhook_redelivery_uses_stable_event_id(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    payment = build_payment(status=PaymentStatus.SUCCEEDED, webhook_url="https://example.com/hook")
    event_id = uuid.uuid4()
    stale_time = datetime.now(UTC) - timedelta(seconds=300)

    async with session_factory() as session:
        async with session.begin():
            session.add(payment)
            event = WebhookOutbox(
                id=event_id,
                payment_id=payment.id,
                payment_status=PaymentStatus.SUCCEEDED,
                webhook_url=payment.webhook_url,
                payload={
                    "event_id": str(event_id),
                    "payment_id": str(payment.id),
                    "status": "succeeded",
                    "amount": str(payment.amount),
                    "currency": payment.currency.value,
                    "correlation_id": "corr-webhook-1",
                },
                status=OutboxStatus.PROCESSING,
            )
            event.updated_at = stale_time
            session.add(event)

    route = respx.post("https://example.com/hook").mock(
        return_value=Response(200, json={"ok": True}),
    )
    dispatcher = WebhookDispatcher(
        session_factory,
        stale_processing_seconds=120.0,
        webhook_timeout_seconds=2.0,
    )
    await dispatcher._process_one()

    assert route.call_count == 1
    import json

    payload = json.loads(route.calls[0].request.content)
    assert payload["event_id"] == str(event_id)
    assert payload["correlation_id"] == "corr-webhook-1"
