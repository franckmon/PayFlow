import pytest
import respx
from httpx import Response

from app.enums import PaymentStatus
from app.extras.psp_gateway import ProductionPaymentGateway
from app.services.payment_gateway import (
    PaymentGatewayError,
    PaymentGatewayNetworkError,
    SimulatedPaymentGateway,
    get_payment_gateway,
)
from tests.factories import build_payment


@respx.mock
@pytest.mark.asyncio
async def test_production_gateway_sends_payment_id_as_idempotency_key() -> None:
    # Arrange
    payment = build_payment()
    route = respx.post("https://psp.example/charge").mock(
        return_value=Response(200, json={"status": "succeeded"}),
    )
    gateway = ProductionPaymentGateway(
        charge_url="https://psp.example/charge",
        api_key="psp-secret-key",
        timeout_seconds=5.0,
    )

    # Act
    result = await gateway.charge(payment)

    # Assert
    assert result.status == PaymentStatus.SUCCEEDED
    assert route.call_count == 1
    request = route.calls[0].request
    assert request.headers["Idempotency-Key"] == str(payment.id)
    assert request.headers["X-Idempotency-Key"] == payment.idempotency_key


@respx.mock
@pytest.mark.asyncio
@pytest.mark.parametrize("status_code", [502, 503, 504])
async def test_production_gateway_ambiguous_status_raises_network_error(
    status_code: int,
) -> None:
    payment = build_payment()
    respx.post("https://psp.example/charge").mock(return_value=Response(status_code))
    gateway = ProductionPaymentGateway(
        charge_url="https://psp.example/charge",
        api_key="psp-secret-key",
        timeout_seconds=5.0,
    )

    with pytest.raises(PaymentGatewayNetworkError):
        await gateway.charge(payment)


@respx.mock
@pytest.mark.asyncio
async def test_production_gateway_500_remains_hard_error() -> None:
    payment = build_payment()
    respx.post("https://psp.example/charge").mock(return_value=Response(500))
    gateway = ProductionPaymentGateway(
        charge_url="https://psp.example/charge",
        api_key="psp-secret-key",
        timeout_seconds=5.0,
    )

    with pytest.raises(PaymentGatewayError):
        await gateway.charge(payment)


@respx.mock
@pytest.mark.asyncio
@pytest.mark.parametrize("status_code", [400, 402, 422])
async def test_production_gateway_business_errors_return_failed(
    status_code: int,
) -> None:
    payment = build_payment()
    respx.post("https://psp.example/charge").mock(return_value=Response(status_code))
    gateway = ProductionPaymentGateway(
        charge_url="https://psp.example/charge",
        api_key="psp-secret-key",
        timeout_seconds=5.0,
    )

    result = await gateway.charge(payment)
    assert result.status == PaymentStatus.FAILED


def test_get_payment_gateway_uses_production_for_prod_with_extensions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.core.config.settings import Settings, get_settings
    from tests.support.secrets import (
        PRODUCTION_API_KEY,
        PRODUCTION_OPS_API_KEY,
        PRODUCTION_PSP_API_KEY,
        PRODUCTION_REDIS_PASSWORD,
        PRODUCTION_WEBHOOK_SIGNING_SECRET,
    )

    env = {
        "APP_NAME": "PayFlow",
        "APP_ENV": "prod",
        "APP_VERSION": "0.1.0",
        "DEBUG": "false",
        "ENVIRONMENT": "docker",
        "PORTFOLIO_EXTENSIONS_ENABLED": "true",
        "DATABASE_URL": "postgresql+asyncpg://u:p@postgres:5432/payflow",
        "RABBITMQ_URL": "amqp://u:p@rabbitmq:5672/",
        "API_KEY": PRODUCTION_API_KEY,
        "OPS_API_KEY": PRODUCTION_OPS_API_KEY,
        "WEBHOOK_SIGNING_SECRET": PRODUCTION_WEBHOOK_SIGNING_SECRET,
        "WEBHOOK_ALLOWED_DOMAINS": "merchant.example.com",
        "PSP_CHARGE_URL": "https://psp.example.com/charge",
        "PSP_API_KEY": PRODUCTION_PSP_API_KEY,
        "OPS_ALLOWED_IPS": "10.0.0.0/8",
        "TRUSTED_PROXY_IPS": "10.0.0.0/8",
        "RATE_LIMIT_ENABLED": "true",
        "REDIS_URL": f"redis://:{PRODUCTION_REDIS_PASSWORD}@redis:6379/0",
    }
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    try:
        settings = Settings()
        assert settings.is_production
        gateway = get_payment_gateway()
        assert isinstance(gateway, ProductionPaymentGateway)
        assert not isinstance(gateway, SimulatedPaymentGateway)
    finally:
        get_settings.cache_clear()


def test_get_payment_gateway_uses_simulated_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.core.config.settings import get_settings

    monkeypatch.setenv("PORTFOLIO_EXTENSIONS_ENABLED", "false")
    get_settings.cache_clear()
    try:
        gateway = get_payment_gateway()
        assert isinstance(gateway, SimulatedPaymentGateway)
    finally:
        get_settings.cache_clear()
