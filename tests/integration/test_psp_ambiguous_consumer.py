import json
from unittest.mock import AsyncMock, MagicMock

import pytest
import respx
from httpx import Response
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.enums import PaymentStatus
from app.extras.psp_gateway import ProductionPaymentGateway
from app.workers.payment_consumer import PaymentConsumer
from tests.factories import build_payment, build_rabbitmq_payload


def _make_message(body: dict) -> MagicMock:
    message = MagicMock()
    message.body = json.dumps(body).encode("utf-8")
    message.delivery_tag = 1
    message.ack = AsyncMock()
    return message


@respx.mock
@pytest.mark.asyncio
async def test_consumer_503_ack_without_dlq(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PORTFOLIO_EXTENSIONS_ENABLED", "true")
    get_settings.cache_clear()

    payment = build_payment()
    async with session_factory() as session:
        session.add(payment)
        await session.commit()

    respx.post("https://psp.example/charge").mock(return_value=Response(503))
    consumer = PaymentConsumer(
        session_factory,
        "amqp://guest:guest@localhost:5672/",
        ProductionPaymentGateway(
            charge_url="https://psp.example/charge",
            api_key="psp-secret-key",
            timeout_seconds=5.0,
        ),
    )
    consumer._handler._dlq_publisher = MagicMock()
    consumer._handler._dlq_publisher.publish_to_dlq = AsyncMock()

    message = _make_message(build_rabbitmq_payload(payment))
    await consumer._handle_message(message)

    message.ack.assert_awaited_once()
    consumer._handler._dlq_publisher.publish_to_dlq.assert_not_awaited()

    async with session_factory() as session:
        from app.repositories.payment_repository import PaymentRepository

        stored = await PaymentRepository(session).get_payment_by_id(payment.id)
        assert stored is not None
        assert stored.status == PaymentStatus.PENDING
        assert stored.ambiguous_since is not None

    get_settings.cache_clear()
