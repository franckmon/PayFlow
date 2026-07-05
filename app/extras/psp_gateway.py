import uuid
from collections import defaultdict

import httpx

from app.core.logger import logger
from app.core.logging.context import build_log_extra
from app.enums import PaymentStatus
from app.infrastructure.http_client import get_http_client
from app.models.payment import Payment
from app.services.payment_gateway import (
    PaymentGatewayError,
    PaymentGatewayNetworkError,
    PaymentGatewayTimeoutError,
    PaymentResult,
)

_AMBIGUOUS_HTTP_STATUS_CODES = frozenset({502, 503, 504})


class IdempotentPspStubGateway:
    """PSP contract stub for integration tests."""

    def __init__(self, *, status: PaymentStatus = PaymentStatus.SUCCEEDED) -> None:
        self._status = status
        self.api_call_count = 0
        self.financial_charge_count = 0
        self._results: dict[str, PaymentResult] = {}

    async def charge(self, payment: Payment) -> PaymentResult:
        key = str(payment.id)
        self.api_call_count += 1
        cached = self._results.get(key)
        if cached is not None:
            return cached
        self.financial_charge_count += 1
        result = PaymentResult(status=self._status)
        self._results[key] = result
        return result


class TrackingPaymentGateway:
    """Test gateway that records charge attempts per payment id."""

    def __init__(self, *, status: PaymentStatus = PaymentStatus.SUCCEEDED) -> None:
        self._status = status
        self.charge_calls: dict[uuid.UUID, int] = defaultdict(int)
        self.idempotency_keys: dict[uuid.UUID, str] = {}

    def charge_count(self, payment_id: uuid.UUID) -> int:
        return self.charge_calls[payment_id]

    async def charge(self, payment: Payment) -> PaymentResult:
        self.charge_calls[payment.id] += 1
        self.idempotency_keys[payment.id] = str(payment.id)
        return PaymentResult(status=self._status)


class ProductionPaymentGateway:
    """HTTP PSP adapter with mandatory idempotency (optional enhancement)."""

    def __init__(
        self,
        *,
        charge_url: str,
        api_key: str,
        timeout_seconds: float = 30.0,
    ) -> None:
        if not charge_url.strip():
            raise ValueError("PSP_CHARGE_URL is required for ProductionPaymentGateway")
        if not api_key.strip():
            raise ValueError("PSP_API_KEY is required for ProductionPaymentGateway")
        self._charge_url = charge_url
        self._api_key = api_key
        self._timeout_seconds = timeout_seconds

    async def charge(self, payment: Payment) -> PaymentResult:
        idempotency_key = str(payment.id)
        log_extra = build_log_extra(
            payment_id=str(payment.id),
            event_type="psp.charge",
            idempotency_key=idempotency_key,
        )
        payload = {
            "payment_id": str(payment.id),
            "client_idempotency_key": payment.idempotency_key,
            "amount": str(payment.amount),
            "currency": payment.currency.value,
        }
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Idempotency-Key": idempotency_key,
            "X-Idempotency-Key": payment.idempotency_key,
            "Content-Type": "application/json",
        }

        try:
            client = get_http_client()
            response = await client.post(
                self._charge_url,
                json=payload,
                headers=headers,
                timeout=self._timeout_seconds,
            )
        except httpx.TimeoutException as exc:
            logger.error("psp_charge_timeout", extra=log_extra)
            raise PaymentGatewayTimeoutError("PSP charge timed out") from exc
        except httpx.HTTPError as exc:
            logger.exception("psp_charge_network_error", extra=log_extra)
            raise PaymentGatewayNetworkError("PSP charge network error") from exc

        if response.status_code in _AMBIGUOUS_HTTP_STATUS_CODES:
            logger.warning(
                "psp_charge_ambiguous",
                extra={**log_extra, "status_code": response.status_code},
            )
            raise PaymentGatewayNetworkError(
                f"PSP charge ambiguous with status {response.status_code}",
            )

        if response.status_code >= 500:
            logger.error(
                "psp_charge_failed",
                extra={**log_extra, "status_code": response.status_code},
            )
            raise PaymentGatewayError(f"PSP charge failed with status {response.status_code}")

        if response.status_code >= 400:
            logger.warning(
                "psp_charge_declined",
                extra={**log_extra, "status_code": response.status_code},
            )
            return PaymentResult(status=PaymentStatus.FAILED)

        body = response.json()
        status_raw = str(body.get("status", PaymentStatus.SUCCEEDED.value)).lower()
        if status_raw == PaymentStatus.FAILED.value:
            return PaymentResult(status=PaymentStatus.FAILED)
        return PaymentResult(status=PaymentStatus.SUCCEEDED)
