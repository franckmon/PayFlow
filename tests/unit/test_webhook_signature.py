import os

import pytest
import respx
from httpx import Response

from app.core.security.webhook_signature import (
    SIGNATURE_HEADER,
    build_signed_payload,
    sign_webhook_payload,
)
from app.services.webhook_service import WebhookService


@respx.mock
@pytest.mark.asyncio
async def test_webhook_includes_hmac_signature_header(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PORTFOLIO_EXTENSIONS_ENABLED", "true")
    from app.core.config import get_settings

    get_settings.cache_clear()

    payload = build_signed_payload(
        event_id="evt-1",
        payment_id="pay-1",
        status="succeeded",
        amount="10.00",
        currency="USD",
        correlation_id="corr-1",
    )
    route = respx.post("https://example.com/hook").mock(
        return_value=Response(200, json={"ok": True}),
    )
    service = WebhookService(timeout_seconds=1.0)

    assert await service.deliver_payload("https://example.com/hook", payload) is True
    request = route.calls[0].request
    assert SIGNATURE_HEADER in request.headers
    expected = sign_webhook_payload(payload, os.environ["WEBHOOK_SIGNING_SECRET"])
    assert request.headers[SIGNATURE_HEADER] == expected

    get_settings.cache_clear()
