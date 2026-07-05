import logging
from collections.abc import Iterator
from contextlib import contextmanager
from unittest.mock import patch

import httpx
import pytest
import respx
from httpx import Response

from app.core.logging.sanitizer import REDACTED, SensitiveDataFilter, sanitize_log_extra
from app.services.webhook_service import BACKOFF_BASE_SECONDS, MAX_WEBHOOK_RETRIES, WebhookService
from tests.factories import build_payment


@contextmanager
def _isolated_webhook_client() -> Iterator[httpx.AsyncClient]:
    client = httpx.AsyncClient(follow_redirects=False)
    with patch("app.services.webhook_service.get_http_client", return_value=client):
        yield client


@pytest.mark.parametrize(
    ("status_code", "expected"),
    [(200, True), (201, True), (400, False), (404, False), (500, False)],
)
@pytest.mark.asyncio
async def test_webhook_status_handling(status_code: int, expected: bool) -> None:
    payment = build_payment(webhook_url="https://example.com/hook")
    service = WebhookService(timeout_seconds=1.0)

    with _isolated_webhook_client(), respx.mock:
        route = respx.post("https://example.com/hook").mock(
            return_value=Response(status_code, json={"ok": True}),
        )
        result = await service.deliver(payment)

    assert result is expected
    if status_code >= 500:
        assert route.call_count == MAX_WEBHOOK_RETRIES
    else:
        assert route.call_count == 1


@respx.mock
@pytest.mark.asyncio
async def test_webhook_retries_on_5xx(monkeypatch: pytest.MonkeyPatch) -> None:
    payment = build_payment(webhook_url="https://example.com/hook")
    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    monkeypatch.setattr("app.services.webhook_service.asyncio.sleep", fake_sleep)

    with _isolated_webhook_client():
        route = respx.post("https://example.com/hook").mock(
            side_effect=[
                Response(503),
                Response(503),
                Response(200, json={"ok": True}),
            ],
        )
        service = WebhookService(timeout_seconds=1.0)
        assert await service.deliver(payment) is True

    assert route.call_count == 3
    assert sleeps == [float(BACKOFF_BASE_SECONDS**1), float(BACKOFF_BASE_SECONDS**2)]


@respx.mock
@pytest.mark.asyncio
async def test_webhook_exhausts_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    payment = build_payment(webhook_url="https://example.com/hook")

    async def fake_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr("app.services.webhook_service.asyncio.sleep", fake_sleep)

    with _isolated_webhook_client():
        route = respx.post("https://example.com/hook").mock(return_value=Response(502))
        service = WebhookService(timeout_seconds=1.0)
        assert await service.deliver(payment) is False

    assert route.call_count == MAX_WEBHOOK_RETRIES


@respx.mock
@pytest.mark.asyncio
async def test_webhook_timeout_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    payment = build_payment(webhook_url="https://example.com/hook")

    async def fake_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr("app.services.webhook_service.asyncio.sleep", fake_sleep)

    with _isolated_webhook_client():
        route = respx.post("https://example.com/hook").mock(
            side_effect=httpx.TimeoutException("timeout"),
        )
        service = WebhookService(timeout_seconds=0.1)
        assert await service.deliver(payment) is False

    assert route.call_count == MAX_WEBHOOK_RETRIES


def test_sanitize_log_extra_redacts_sensitive_keys() -> None:
    result = sanitize_log_extra({"api_key": "secret", "payment_id": "abc"})
    assert result["api_key"] == REDACTED
    assert result["payment_id"] == "abc"


def test_sensitive_data_filter() -> None:
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname="",
        lineno=0,
        msg="msg",
        args=(),
        exc_info=None,
    )
    record.authorization = "Bearer token"
    SensitiveDataFilter().filter(record)
    assert record.authorization == REDACTED
