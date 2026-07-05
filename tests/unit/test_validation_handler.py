import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import get_settings
from app.main import create_app
from tests.support.auth_overrides import apply_api_key_auth_override, clear_api_key_auth_override
from tests.support.production_app import apply_production_env, patch_production_runtime_dependencies

_INVALID_PAYMENT_PAYLOAD = {
    "amount": "not-a-number",
    "currency": "USD",
    "description": "validation test",
    "metadata": {},
    "webhook_url": "https://example.com/webhook",
}


@pytest.mark.asyncio
async def test_production_validation_error_is_sanitized(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    apply_production_env(monkeypatch)
    patch_production_runtime_dependencies(monkeypatch)

    app = create_app()
    apply_api_key_auth_override(app)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/api/v1/payments",
            headers={
                "X-Idempotency-Key": "validation-prod-001",
            },
            json=_INVALID_PAYMENT_PAYLOAD,
        )

    clear_api_key_auth_override(app)
    assert response.status_code == 422
    body = response.json()
    assert body == {"detail": "Invalid request payload"}
    assert "loc" not in body
    assert "input" not in body
    assert "ctx" not in body

    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_development_validation_error_includes_details(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_ENV", "test")
    get_settings.cache_clear()

    app = create_app()
    apply_api_key_auth_override(app)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/api/v1/payments",
            headers={
                "X-Idempotency-Key": "validation-dev-001",
            },
            json=_INVALID_PAYMENT_PAYLOAD,
        )

    clear_api_key_auth_override(app)
    assert response.status_code == 422
    body = response.json()
    assert isinstance(body["detail"], list)
    assert body["detail"]
    first_error = body["detail"][0]
    assert "loc" in first_error
    assert "type" in first_error

    get_settings.cache_clear()
