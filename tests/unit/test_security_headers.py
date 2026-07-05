import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import get_settings
from app.main import create_app
from tests.support.production_app import apply_production_env, patch_production_runtime_dependencies

_EXPECTED_SECURITY_HEADERS = {
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Content-Security-Policy": (
        "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
    ),
}


@pytest.mark.asyncio
async def test_production_responses_include_security_headers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    apply_production_env(monkeypatch)
    patch_production_runtime_dependencies(monkeypatch)

    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/live")

    assert response.status_code == 200
    for header, value in _EXPECTED_SECURITY_HEADERS.items():
        assert response.headers.get(header) == value

    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_non_production_responses_omit_security_headers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_ENV", "test")
    get_settings.cache_clear()

    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/live")

    assert response.status_code == 200
    for header in _EXPECTED_SECURITY_HEADERS:
        assert header not in response.headers

    get_settings.cache_clear()
