import asyncio
import random
from dataclasses import dataclass
from typing import Protocol

from app.enums import PaymentStatus
from app.models.payment import Payment


class PaymentGatewayError(Exception):
    pass


class PaymentGatewayNetworkError(PaymentGatewayError):
    """Transient network failure or ambiguous PSP response (optional enhancement)."""


class PaymentGatewayTimeoutError(PaymentGatewayError):
    """PSP charge timed out — outcome unknown (optional enhancementn)."""


@dataclass(frozen=True)
class PaymentResult:
    status: PaymentStatus


class PaymentGateway(Protocol):
    async def charge(self, payment: Payment) -> PaymentResult: ...


class SimulatedPaymentGateway:
    """Test-assignment gateway: async sleep 2–5s, 90% success / 10% fail."""

    async def charge(self, payment: Payment) -> PaymentResult:
        delay = random.uniform(2.0, 5.0)
        await asyncio.sleep(delay)
        status = PaymentStatus.SUCCEEDED if random.random() < 0.9 else PaymentStatus.FAILED
        return PaymentResult(status=status)


class MockPaymentGateway:
    """Deterministic gateway for unit tests — no sleep, no randomness."""

    def __init__(self, *, status: PaymentStatus = PaymentStatus.SUCCEEDED) -> None:
        self._status = status

    async def charge(self, payment: Payment) -> PaymentResult:
        return PaymentResult(status=self._status)


def get_payment_gateway() -> PaymentGateway:
    """Return gateway for the current mode."""
    from app.core.config import get_settings

    settings = get_settings()
    if settings.portfolio_extensions_enabled and settings.is_production:
        from app.extras.psp_gateway import ProductionPaymentGateway

        return ProductionPaymentGateway(
            charge_url=settings.PSP_CHARGE_URL,
            api_key=settings.PSP_API_KEY,
            timeout_seconds=settings.PSP_TIMEOUT_SECONDS,
        )
    return SimulatedPaymentGateway()
