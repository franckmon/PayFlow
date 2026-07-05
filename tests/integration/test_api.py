import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security.api_key import hash_api_key
from tests.factories import build_payment
from tests.support.api_assertions import assert_payment_created


@pytest.mark.asyncio
async def test_health_without_api_key(api_client: AsyncClient) -> None:
    response = await api_client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"

    ready = await api_client.get("/ready")
    assert ready.status_code in {200, 503}
    assert "checks" in ready.json()


@pytest.mark.asyncio
async def test_create_payment_success(
    api_client: AsyncClient,
    api_headers: dict[str, str],
) -> None:
    response = await api_client.post(
        "/api/v1/payments",
        headers=api_headers,
        json={
            "amount": "100.50",
            "currency": "USD",
            "description": "API test payment",
            "metadata": {"order": "api-1"},
            "webhook_url": "https://example.com/webhook",
        },
    )
    body = assert_payment_created(response)
    assert body["status"] == "pending"
    payment_id = body["payment_id"]

    get_response = await api_client.get(
        f"/api/v1/payments/{payment_id}",
        headers={"X-API-Key": api_headers["X-API-Key"]},
    )
    assert get_response.status_code == 200
    assert get_response.json()["id"] == payment_id


@pytest.mark.asyncio
async def test_create_payment_idempotent_returns_200(
    api_client: AsyncClient,
    api_headers: dict[str, str],
) -> None:
    payload = {
        "amount": "10.00",
        "currency": "EUR",
        "description": "idempotent",
        "metadata": {},
        "webhook_url": "https://example.com/webhook",
    }
    first = await api_client.post("/api/v1/payments", headers=api_headers, json=payload)
    second = await api_client.post("/api/v1/payments", headers=api_headers, json=payload)

    first_body = assert_payment_created(first)
    second_body = assert_payment_created(second, expected_status=200)
    assert first_body["payment_id"] == second_body["payment_id"]


@pytest.mark.asyncio
async def test_missing_api_key_returns_401(api_client: AsyncClient) -> None:
    response = await api_client.post(
        "/api/v1/payments",
        headers={"X-Idempotency-Key": "no-key"},
        json={
            "amount": "1.00",
            "currency": "USD",
            "description": "unauth",
            "metadata": {},
            "webhook_url": "https://example.com/webhook",
        },
    )
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_invalid_api_key_returns_401(api_client: AsyncClient) -> None:
    response = await api_client.get(
        "/api/v1/payments/" + str(uuid.uuid4()),
        headers={"X-API-Key": "wrong-key-value-12345"},
    )
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_get_payment_not_found(
    api_client: AsyncClient,
    api_headers: dict[str, str],
) -> None:
    response = await api_client.get(
        f"/api/v1/payments/{uuid.uuid4()}",
        headers={"X-API-Key": api_headers["X-API-Key"]},
    )
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_get_payment_wrong_api_key_hash_returns_404(
    api_client: AsyncClient,
    api_headers: dict[str, str],
    db_session: AsyncSession,
) -> None:
    other_payment = build_payment(api_key_hash=hash_api_key("other-api-key-minimum-16"))
    db_session.add(other_payment)
    await db_session.commit()

    response = await api_client.get(
        f"/api/v1/payments/{other_payment.id}",
        headers={"X-API-Key": api_headers["X-API-Key"]},
    )
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_invalid_amount_rejected(
    api_client: AsyncClient,
    api_headers: dict[str, str],
) -> None:
    response = await api_client.post(
        "/api/v1/payments",
        headers={**api_headers, "X-Idempotency-Key": "bad-amount"},
        json={
            "amount": "0",
            "currency": "USD",
            "description": "bad",
            "metadata": {},
            "webhook_url": "https://example.com/webhook",
        },
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_empty_idempotency_key_rejected(
    api_client: AsyncClient,
    api_headers: dict[str, str],
) -> None:
    response = await api_client.post(
        "/api/v1/payments",
        headers={**api_headers, "X-Idempotency-Key": "   "},
        json={
            "amount": "1.00",
            "currency": "USD",
            "description": "bad key",
            "metadata": {},
            "webhook_url": "https://example.com/webhook",
        },
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_outbox_ops_endpoint(
    api_client: AsyncClient,
    portfolio_api_client: AsyncClient,
    api_headers: dict[str, str],
    ops_headers: dict[str, str],
) -> None:
    await api_client.post(
        "/api/v1/payments",
        headers={**api_headers, "X-Idempotency-Key": "ops-outbox"},
        json={
            "amount": "5.00",
            "currency": "USD",
            "description": "ops",
            "metadata": {},
            "webhook_url": "https://example.com/webhook",
        },
    )
    response = await portfolio_api_client.get(
        "/api/v1/ops/outbox",
        headers=ops_headers,
    )
    assert response.status_code == 200
    assert response.json()["pending"] >= 1


@pytest.mark.asyncio
async def test_localhost_webhook_rejected(api_client, api_headers: dict[str, str]) -> None:
    response = await api_client.post(
        "/api/v1/payments",
        headers={**api_headers, "X-Idempotency-Key": "ssrf-key"},
        json={
            "amount": "1.00",
            "currency": "USD",
            "description": "ssrf",
            "metadata": {},
            "webhook_url": "http://127.0.0.1/hook",
        },
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_idempotency_body_mismatch_returns_409(
    api_client: AsyncClient,
    api_headers: dict[str, str],
) -> None:
    payload = {
        "amount": "10.00",
        "currency": "USD",
        "description": "idem",
        "metadata": {},
        "webhook_url": "https://example.com/webhook",
    }
    first = await api_client.post(
        "/api/v1/payments",
        headers={**api_headers, "X-Idempotency-Key": "strict-idem"},
        json=payload,
    )
    assert first.status_code == 202

    conflict = await api_client.post(
        "/api/v1/payments",
        headers={**api_headers, "X-Idempotency-Key": "strict-idem"},
        json={**payload, "amount": "99.00"},
    )
    assert conflict.status_code == 409


@pytest.mark.asyncio
async def test_idempotency_metadata_mismatch_returns_409(
    api_client: AsyncClient,
    api_headers: dict[str, str],
) -> None:
    payload = {
        "amount": "10.00",
        "currency": "USD",
        "description": "idem",
        "metadata": {"order": "1"},
        "webhook_url": "https://example.com/webhook",
    }
    first = await api_client.post(
        "/api/v1/payments",
        headers={**api_headers, "X-Idempotency-Key": "meta-idem"},
        json=payload,
    )
    assert first.status_code == 202

    conflict = await api_client.post(
        "/api/v1/payments",
        headers={**api_headers, "X-Idempotency-Key": "meta-idem"},
        json={**payload, "metadata": {"order": "2"}},
    )
    assert conflict.status_code == 409


@pytest.mark.asyncio
async def test_create_payment_returns_correlation_id_header(
    api_client: AsyncClient,
    api_headers: dict[str, str],
) -> None:
    response = await api_client.post(
        "/api/v1/payments",
        headers={**api_headers, "X-Idempotency-Key": "corr-header"},
        json={
            "amount": "1.00",
            "currency": "USD",
            "description": "corr",
            "metadata": {},
            "webhook_url": "https://example.com/webhook",
        },
    )
    assert response.status_code == 202
    assert "X-Correlation-Id" in response.headers
    assert response.headers["X-Correlation-Id"]


@pytest.mark.asyncio
async def test_trace_endpoint(
    api_client: AsyncClient,
    portfolio_api_client: AsyncClient,
    api_headers: dict[str, str],
    ops_headers: dict[str, str],
) -> None:
    create = await api_client.post(
        "/api/v1/payments",
        headers={**api_headers, "X-Idempotency-Key": "trace-key"},
        json={
            "amount": "7.00",
            "currency": "USD",
            "description": "trace",
            "metadata": {},
            "webhook_url": "https://example.com/webhook",
        },
    )
    payment_id = create.json()["payment_id"]
    response = await portfolio_api_client.get(
        f"/api/v1/ops/payments/{payment_id}/trace",
        headers=ops_headers,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["stages"]["api_payment_created"] is True
    assert body["stages"]["outbox_event_stored"] is True
    assert "webhook_delivered" in body["stages"]
