import json
import uuid
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock

import pytest
import respx
from httpx import Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.enums import Currency, OutboxStatus, PaymentStatus
from app.models.outbox import Outbox
from app.repositories.payment_repository import PaymentRepository
from app.services.payment_gateway import MockPaymentGateway
from app.services.payment_service import PaymentService
from app.workers.outbox_dispatcher import OutboxDispatcher
from app.workers.payment_consumer import PaymentConsumer
from app.workers.rabbitmq_publisher import RabbitMQPublisher
from tests.factories import DEFAULT_API_KEY_HASH
from tests.support.rabbitmq_topology import get_one_payments_message_body

pytestmark = [pytest.mark.integration, pytest.mark.e2e]


def _make_message(body: dict) -> MagicMock:
    message = MagicMock()
    message.body = json.dumps(body).encode("utf-8")
    message.delivery_tag = 1
    message.ack = AsyncMock()
    return message


@respx.mock
@pytest.mark.asyncio
async def test_e2e_payment_pipeline_with_real_rabbitmq(
    session_factory: async_sessionmaker[AsyncSession],
    clean_rabbitmq: str,
) -> None:
    rabbitmq_url = clean_rabbitmq
    correlation_id = f"corr-e2e-{uuid.uuid4()}"
    webhook_url = "https://example.com/e2e-webhook"
    route = respx.post(webhook_url).mock(return_value=Response(200, json={"ok": True}))

    async with session_factory() as session:
        service = PaymentService(session)
        result = await service.create_payment(
            amount=Decimal("42.00"),
            currency=Currency.USD,
            description="E2E payment",
            metadata={"source": "e2e"},
            webhook_url=webhook_url,
            idempotency_key=f"e2e-{uuid.uuid4()}",
            api_key_hash=DEFAULT_API_KEY_HASH,
            request_id=correlation_id,
        )
        payment_id = result.payment.id

    publisher = RabbitMQPublisher(rabbitmq_url)
    await publisher.connect()
    dispatcher = OutboxDispatcher(session_factory, publisher, poll_interval_seconds=0.1)

    published = False
    for _ in range(20):
        if await dispatcher._process_batch():
            published = True
            break
    assert published is True
    await publisher.close()

    message_body = await get_one_payments_message_body(rabbitmq_url, timeout=10)
    assert message_body is not None

    rabbit_payload = json.loads(message_body.decode("utf-8"))
    assert rabbit_payload["amount"] == "42.00"
    assert isinstance(rabbit_payload["amount"], str)

    consumer = PaymentConsumer(
        session_factory,
        rabbitmq_url,
        MockPaymentGateway(status=PaymentStatus.SUCCEEDED),
        prefetch_count=1,
    )
    message = _make_message(rabbit_payload)
    await consumer._handle_message(message)

    async with session_factory() as session:
        payment = await PaymentRepository(session).get_payment_by_id(payment_id)
        assert payment is not None
        assert payment.status == PaymentStatus.SUCCEEDED

        outbox_result = await session.execute(
            select(Outbox).where(Outbox.payment_id == payment_id),
        )
        outbox_events = list(outbox_result.scalars().all())
        assert len(outbox_events) == 1
        assert outbox_events[0].status == OutboxStatus.SENT
        assert outbox_events[0].correlation_id == correlation_id

    assert route.call_count == 1
    body = route.calls[0].request.read()
    payload = json.loads(body)
    assert "payment_id" in payload
    assert payload["payment_id"] == str(payment_id)
    assert payload["status"] == PaymentStatus.SUCCEEDED.value
    assert payload["amount"] == 42.0
    assert payload["currency"] == Currency.USD.value
