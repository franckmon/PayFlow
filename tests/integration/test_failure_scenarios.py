import uuid
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy.exc import SQLAlchemyError

from app.main import create_app
from app.services.payment_service import PaymentService


@pytest.mark.asyncio
async def test_database_error_handler_returns_500(
    api_client,
    api_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def boom(*_args, **_kwargs):
        raise SQLAlchemyError("db down")

    monkeypatch.setattr(PaymentService, "create_payment", boom)

    response = await api_client.post(
        "/api/v1/payments",
        headers={**api_headers, "X-Idempotency-Key": "db-fail"},
        json={
            "amount": "1.00",
            "currency": "USD",
            "description": "fail",
            "metadata": {},
            "webhook_url": "https://example.com/webhook",
        },
    )
    assert response.status_code == 500
    assert response.json()["detail"] == "Internal server error"


@pytest.mark.asyncio
async def test_health_checks_mocked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.api.v1.routes.health.check_database", AsyncMock(return_value=True))
    monkeypatch.setattr("app.api.v1.routes.health.check_rabbitmq", AsyncMock(return_value=False))

    from httpx import ASGITransport, AsyncClient

    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/ready")

    assert response.status_code == 503
    assert response.json()["status"] == "degraded"


@pytest.mark.asyncio
async def test_ops_queues_and_dlq_mocked(portfolio_api_client, ops_headers: dict[str, str]) -> None:
    with (
        patch(
            "app.api.v1.routes.ops.RabbitMqOps.get_queue_depths",
            new=AsyncMock(return_value={"payments.new": 1, "payments.dlq": 2}),
        ),
        patch(
            "app.api.v1.routes.ops.RabbitMqOps.peek_dlq_messages",
            new=AsyncMock(return_value=[]),
        ),
        patch(
            "app.api.v1.routes.ops.RabbitMqOps.replay_dlq_messages",
            new=AsyncMock(return_value=1),
        ),
    ):
        queues = await portfolio_api_client.get("/api/v1/ops/queues", headers=ops_headers)
        dlq = await portfolio_api_client.get("/api/v1/ops/dlq", headers=ops_headers)
        replay = await portfolio_api_client.post("/api/v1/ops/dlq/replay", headers=ops_headers)

    assert queues.status_code == 200
    assert dlq.status_code == 200
    assert replay.status_code == 200
    assert replay.json()["replayed"] == 1


@pytest.mark.asyncio
async def test_trace_not_found(portfolio_api_client, ops_headers: dict[str, str]) -> None:
    response = await portfolio_api_client.get(
        f"/api/v1/ops/payments/{uuid.uuid4()}/trace",
        headers=ops_headers,
    )
    assert response.status_code == 404
