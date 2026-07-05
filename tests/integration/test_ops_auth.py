import uuid
from unittest.mock import AsyncMock, patch

import pytest


@pytest.mark.asyncio
async def test_ops_endpoints_reject_business_api_key(
    portfolio_api_client,
    api_headers: dict[str, str],
) -> None:
    response = await portfolio_api_client.get(
        "/api/v1/ops/outbox",
        headers={"X-API-Key": api_headers["X-API-Key"]},
    )
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_ops_endpoints_accept_ops_key(
    portfolio_api_client,
    ops_headers: dict[str, str],
) -> None:
    with patch(
        "app.api.v1.routes.ops.RabbitMqOps.get_queue_depths",
        new=AsyncMock(return_value={"payments.new": 0, "payments.dlq": 0}),
    ):
        response = await portfolio_api_client.get("/api/v1/ops/queues", headers=ops_headers)
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_business_api_rejects_ops_key(
    api_client,
    ops_headers: dict[str, str],
) -> None:
    response = await api_client.get(
        f"/api/v1/payments/{uuid.uuid4()}",
        headers=ops_headers,
    )
    assert response.status_code == 401
