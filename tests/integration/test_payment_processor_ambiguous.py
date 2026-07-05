import pytest
import respx
from httpx import Response
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.enums import PaymentStatus
from app.extras.psp_gateway import ProductionPaymentGateway
from app.services.payment_processor import AmbiguousPaymentError, PaymentProcessor
from tests.factories import build_payment


@respx.mock
@pytest.mark.asyncio
async def test_processor_503_marks_ambiguous_not_terminal(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange
    monkeypatch.setenv("PORTFOLIO_EXTENSIONS_ENABLED", "true")
    get_settings.cache_clear()

    payment = build_payment()
    async with session_factory() as session:
        session.add(payment)
        await session.commit()

    respx.post("https://psp.example/charge").mock(return_value=Response(503))
    gateway = ProductionPaymentGateway(
        charge_url="https://psp.example/charge",
        api_key="psp-secret-key",
        timeout_seconds=5.0,
    )

    # Act / Assert
    async with session_factory() as session:
        processor = PaymentProcessor(session, gateway)
        with pytest.raises(AmbiguousPaymentError):
            await processor.process(payment.id)

    async with session_factory() as session:
        from app.repositories.payment_repository import PaymentRepository

        stored = await PaymentRepository(session).get_payment_by_id(payment.id)
        assert stored is not None
        assert stored.status == PaymentStatus.PENDING
        assert stored.ambiguous_since is not None
