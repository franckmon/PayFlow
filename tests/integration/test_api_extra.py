import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_idempotency_key_too_long(
    api_client: AsyncClient,
    api_headers: dict[str, str],
) -> None:
    response = await api_client.post(
        "/api/v1/payments",
        headers={**api_headers, "X-Idempotency-Key": "x" * 256},
        json={
            "amount": "1.00",
            "currency": "USD",
            "description": "long key",
            "metadata": {},
            "webhook_url": "https://example.com/webhook",
        },
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_get_payment_logs_and_returns(
    api_client: AsyncClient,
    api_headers: dict[str, str],
) -> None:
    create = await api_client.post(
        "/api/v1/payments",
        headers={**api_headers, "X-Idempotency-Key": "get-payment-key"},
        json={
            "amount": "3.00",
            "currency": "USD",
            "description": "get",
            "metadata": {},
            "webhook_url": "https://example.com/webhook",
        },
    )
    payment_id = create.json()["payment_id"]
    response = await api_client.get(
        f"/api/v1/payments/{payment_id}",
        headers={"X-API-Key": api_headers["X-API-Key"]},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == payment_id
    assert body["status"] == "pending"
    assert "idempotency_key" not in body
    assert "webhook_url" not in body
