import asyncio
from urllib.parse import urlparse

import httpx

from app.core.config import get_settings
from app.core.domain.money import serialize_amount
from app.core.logger import logger
from app.core.logging.context import build_log_extra
from app.core.security.ssrf import UnsafeWebhookUrlError, validate_webhook_url
from app.core.security.webhook_signature import (
    SIGNATURE_HEADER,
    build_signed_payload,
    sign_webhook_payload,
)
from app.infrastructure.http_client import get_http_client
from app.infrastructure.rate_limit_store import RateLimitStore, create_rate_limit_store
from app.models.payment import Payment

MAX_WEBHOOK_RETRIES = 3
BACKOFF_BASE_SECONDS = 2

_webhook_rate_store: RateLimitStore | None = None


def _webhook_rate_store_instance() -> RateLimitStore:
    global _webhook_rate_store
    if _webhook_rate_store is None:
        settings = get_settings()
        _webhook_rate_store = create_rate_limit_store(
            redis_url=settings.REDIS_URL,
            production=settings.is_production,
        )
    return _webhook_rate_store


def _merchant_key(webhook_url: str) -> str:
    host = urlparse(webhook_url).hostname or "unknown"
    return host.lower()


def _assignment_payload(payment: Payment) -> dict[str, object]:
    """Minimal webhook body per test assignment."""
    return {
        "payment_id": str(payment.id),
        "status": payment.status.value,
        "amount": float(payment.amount),
        "currency": payment.currency.value,
    }


class WebhookService:
    """Delivers webhook payloads to merchant URLs with up to 3 retries."""

    def __init__(self, timeout_seconds: float = 5.0) -> None:
        self._timeout_seconds = timeout_seconds

    async def deliver(self, payment: Payment) -> bool:
        settings = get_settings()
        if settings.portfolio_extensions_enabled:
            payload = build_signed_payload(
                event_id=str(payment.id),
                payment_id=str(payment.id),
                status=payment.status.value,
                amount=serialize_amount(payment.amount),
                currency=payment.currency.value,
                correlation_id=str(payment.id),
            )
        else:
            payload = _assignment_payload(payment)
        return await self.deliver_payload(payment.webhook_url, payload)

    async def deliver_payload(self, webhook_url: str, payload: dict[str, object]) -> bool:
        payment_id = str(payload.get("payment_id", ""))
        log_extra = build_log_extra(
            payment_id=payment_id or None,
            event_type="webhook.delivery",
            correlation_id=str(payload.get("correlation_id", "")) or None,
        )

        settings = get_settings()
        headers: dict[str, str] = {}

        if settings.portfolio_extensions_enabled:
            merchant = _merchant_key(webhook_url)
            allowed = await _webhook_rate_store_instance().allow(
                f"webhook:{merchant}",
                limit=settings.WEBHOOK_RATE_LIMIT_PER_MERCHANT,
                window_seconds=settings.WEBHOOK_RATE_LIMIT_WINDOW_SECONDS,
            )
            if not allowed:
                logger.warning(
                    "webhook_rate_limited",
                    extra={**log_extra, "merchant_host": merchant},
                )
                return False

            try:
                self._validate_url(webhook_url)
            except UnsafeWebhookUrlError:
                logger.error(
                    "webhook_ssrf_blocked",
                    extra={**log_extra, "retryable": False},
                )
                return False

            signature = sign_webhook_payload(payload, settings.WEBHOOK_SIGNING_SECRET)
            headers = {SIGNATURE_HEADER: signature}

        for attempt in range(1, MAX_WEBHOOK_RETRIES + 1):
            try:
                client = get_http_client()
                response = await client.post(
                    webhook_url,
                    json=payload,
                    headers=headers,
                    timeout=self._timeout_seconds,
                )

                if 400 <= response.status_code < 500:
                    logger.warning(
                        "webhook_failed",
                        extra={
                            **log_extra,
                            "status_code": response.status_code,
                            "retryable": False,
                        },
                    )
                    return False

                if response.is_success:
                    logger.info("webhook_delivered", extra=log_extra)
                    return True

                logger.warning(
                    "webhook_failed",
                    extra={
                        **log_extra,
                        "status_code": response.status_code,
                        "retryable": attempt < MAX_WEBHOOK_RETRIES,
                    },
                )

            except (httpx.TimeoutException, httpx.NetworkError, httpx.ConnectError):
                logger.warning(
                    "webhook_failed",
                    extra={**log_extra, "retryable": attempt < MAX_WEBHOOK_RETRIES},
                )

            if attempt < MAX_WEBHOOK_RETRIES:
                backoff = float(BACKOFF_BASE_SECONDS**attempt)
                logger.warning(
                    "retry_attempt",
                    extra={
                        **log_extra,
                        "attempt": attempt,
                        "backoff_seconds": backoff,
                    },
                )
                await asyncio.sleep(backoff)

        logger.error("webhook_failed", extra={**log_extra, "final": True})
        return False

    def _validate_url(self, webhook_url: str) -> str:
        settings = get_settings()
        allowed = settings.WEBHOOK_ALLOWED_DOMAINS.strip()
        allowed_domains = (
            frozenset(domain.strip().lower() for domain in allowed.split(",") if domain.strip())
            if allowed
            else None
        )
        return validate_webhook_url(
            webhook_url,
            allowed_domains=allowed_domains,
            require_https=settings.is_production,
        )
