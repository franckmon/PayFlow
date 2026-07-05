import pytest
from httpx import ASGITransport, AsyncClient
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from app.core.middleware.rate_limit import (
    RateLimitMiddleware,
    RateLimitRule,
    build_rate_limit_key,
    is_exempt_path,
    resolve_rate_limit_rule,
)
from app.infrastructure.brute_force_store import BruteForceGuard
from app.infrastructure.rate_limit_store import SlidingWindowCounter


async def _ok(_request: Request) -> Response:
    return JSONResponse({"ok": True})


async def _unauthorized(_request: Request) -> Response:
    return JSONResponse({"detail": "Invalid or missing API key"}, status_code=401)


def _build_test_app(
    *,
    enabled: bool = True,
    counter: SlidingWindowCounter | None = None,
    brute_force: BruteForceGuard | None = None,
) -> Starlette:
    routes = [
        Route("/health", _ok),
        Route("/api/v1/payments", _ok, methods=["POST"]),
        Route("/api/v1/payments/unauth", _unauthorized, methods=["GET"]),
        Route("/api/v1/payments/{payment_id}", _ok, methods=["GET"]),
        Route("/api/v1/ops/metrics", _ok, methods=["GET"]),
    ]
    app = Starlette(routes=routes)
    app.add_middleware(
        RateLimitMiddleware,
        enabled=enabled,
        counter=counter,
        brute_force=brute_force,
    )
    return app


@pytest.mark.asyncio
async def test_payment_write_rate_limit_by_api_key() -> None:
    counter = SlidingWindowCounter()
    app = _build_test_app(counter=counter)
    headers = {"X-API-Key": "client-a-key-123456"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for _ in range(10):
            response = await client.post("/api/v1/payments", headers=headers)
            assert response.status_code == 200

        blocked = await client.post("/api/v1/payments", headers=headers)
        assert blocked.status_code == 429
        assert blocked.json()["detail"] == "Rate limit exceeded"
        assert blocked.headers.get("Retry-After")


@pytest.mark.asyncio
async def test_payment_write_rate_limit_bypass_with_different_api_key() -> None:
    counter = SlidingWindowCounter()
    app = _build_test_app(counter=counter)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for _ in range(10):
            assert (
                await client.post(
                    "/api/v1/payments",
                    headers={"X-API-Key": "client-a-key-123456"},
                )
            ).status_code == 200

        blocked = await client.post(
            "/api/v1/payments",
            headers={"X-API-Key": "client-a-key-123456"},
        )
        assert blocked.status_code == 429

        allowed = await client.post(
            "/api/v1/payments",
            headers={"X-API-Key": "client-b-key-123456"},
        )
        assert allowed.status_code == 200


@pytest.mark.asyncio
async def test_read_endpoint_rate_limit_by_ip() -> None:
    counter = SlidingWindowCounter()
    app = _build_test_app(counter=counter)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for index in range(60):
            response = await client.get(f"/api/v1/payments/{index}")
            assert response.status_code == 200

        blocked = await client.get("/api/v1/payments/extra")
        assert blocked.status_code == 429


@pytest.mark.asyncio
async def test_ops_endpoint_rate_limit_by_ip() -> None:
    counter = SlidingWindowCounter()
    app = _build_test_app(counter=counter)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for _ in range(20):
            assert (await client.get("/api/v1/ops/metrics")).status_code == 200

        blocked = await client.get("/api/v1/ops/metrics")
        assert blocked.status_code == 429


@pytest.mark.asyncio
async def test_health_endpoint_is_exempt() -> None:
    counter = SlidingWindowCounter()
    app = _build_test_app(counter=counter)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for _ in range(100):
            assert (await client.get("/health")).status_code == 200


@pytest.mark.asyncio
async def test_brute_force_lockout_after_failed_auth() -> None:
    brute_force = BruteForceGuard(max_failures=3, block_seconds=60.0)
    app = _build_test_app(brute_force=brute_force)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for _ in range(3):
            response = await client.get("/api/v1/payments/unauth")
            assert response.status_code == 401

        blocked = await client.get("/api/v1/payments/unauth")
        assert blocked.status_code == 429
        assert blocked.json()["detail"] == "Too many failed authentication attempts"


@pytest.mark.asyncio
async def test_brute_force_resets_after_block_window(monkeypatch: pytest.MonkeyPatch) -> None:
    now = {"value": 1000.0}

    def fake_monotonic() -> float:
        return now["value"]

    monkeypatch.setattr("app.infrastructure.brute_force_store.time.monotonic", fake_monotonic)

    brute_force = BruteForceGuard(max_failures=2, block_seconds=30.0)
    app = _build_test_app(brute_force=brute_force)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/api/v1/payments/unauth")).status_code == 401
        assert (await client.get("/api/v1/payments/unauth")).status_code == 401
        assert (await client.get("/api/v1/payments/unauth")).status_code == 429

        now["value"] += 31.0
        response = await client.get("/api/v1/payments/unauth")
        assert response.status_code == 401


@pytest.mark.asyncio
async def test_sliding_window_counter_resets_after_window(monkeypatch: pytest.MonkeyPatch) -> None:
    now = {"value": 0.0}

    def fake_monotonic() -> float:
        return now["value"]

    monkeypatch.setattr("app.infrastructure.rate_limit_store.time.monotonic", fake_monotonic)

    counter = SlidingWindowCounter()
    assert await counter.allow("k", limit=2, window_seconds=10.0)
    assert await counter.allow("k", limit=2, window_seconds=10.0)
    assert not await counter.allow("k", limit=2, window_seconds=10.0)

    now["value"] = 11.0
    assert await counter.allow("k", limit=2, window_seconds=10.0)


def test_resolve_rate_limit_rules() -> None:
    assert resolve_rate_limit_rule("POST", "/api/v1/payments") == RateLimitRule(10, 10.0, "api_key")
    assert resolve_rate_limit_rule("GET", "/api/v1/payments/abc") == RateLimitRule(60, 60.0, "ip")
    assert resolve_rate_limit_rule("GET", "/api/v1/ops/metrics") == RateLimitRule(
        20, 60.0, "ops_key"
    )
    assert resolve_rate_limit_rule("GET", "/health") is None


def test_is_exempt_path() -> None:
    assert is_exempt_path("/health")
    assert is_exempt_path("/live")
    assert is_exempt_path("/ready")
    assert not is_exempt_path("/metrics")
    assert is_exempt_path("/docs")
    assert is_exempt_path("/openapi.json")
    assert not is_exempt_path("/api/v1/payments")


def test_build_rate_limit_key_falls_back_to_ip_without_api_key() -> None:
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/payments",
        "headers": [],
        "client": ("127.0.0.1", 12345),
    }
    request = Request(scope)
    rule = RateLimitRule(max_requests=10, window_seconds=10.0, key_kind="api_key")
    assert build_rate_limit_key(request, rule) == "ip:127.0.0.1"
