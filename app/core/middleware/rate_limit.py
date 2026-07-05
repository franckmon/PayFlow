from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp

from app.core.logger import logger
from app.core.logging.context import build_log_extra
from app.core.security.api_key import hash_api_key
from app.core.security.client_ip import extract_client_ip
from app.infrastructure.brute_force_store import (
    MemoryBruteForceGuard,
    RedisBruteForceGuard,
    create_brute_force_guard,
)
from app.infrastructure.rate_limit_store import (
    MemoryRateLimitStore,
    RateLimitStore,
    create_rate_limit_store,
)

EXEMPT_PATH_PREFIXES = (
    "/health",
    "/live",
    "/ready",
    "/docs",
    "/redoc",
    "/openapi.json",
)

BRUTE_FORCE_MAX_FAILURES = 5
BRUTE_FORCE_BLOCK_SECONDS = 300.0

RateLimitKeyKind = Literal["ip", "api_key", "ops_key"]


@dataclass(frozen=True)
class RateLimitRule:
    max_requests: int
    window_seconds: float
    key_kind: RateLimitKeyKind


def is_exempt_path(path: str) -> bool:
    return any(path == prefix or path.startswith(f"{prefix}/") for prefix in EXEMPT_PATH_PREFIXES)


def resolve_rate_limit_rule(method: str, path: str) -> RateLimitRule | None:
    if is_exempt_path(path):
        return None
    if path.startswith("/api/v1/ops") or path == "/metrics":
        return RateLimitRule(max_requests=20, window_seconds=60.0, key_kind="ops_key")
    if path.startswith("/api/v1/payments"):
        if method.upper() == "GET":
            return RateLimitRule(max_requests=60, window_seconds=60.0, key_kind="ip")
        return RateLimitRule(max_requests=10, window_seconds=10.0, key_kind="api_key")
    return None


def build_rate_limit_key(
    request: Request,
    rule: RateLimitRule,
    *,
    trusted_proxy_ips: str = "",
) -> str:
    if rule.key_kind == "api_key":
        api_key = request.headers.get("X-API-Key")
        if api_key:
            return f"key:{hash_api_key(api_key)}"
    if rule.key_kind == "ops_key":
        ops_key = request.headers.get("X-Ops-Key")
        client_ip = extract_client_ip(request, trusted_proxy_ips=trusted_proxy_ips)
        if ops_key:
            return f"ops:{hash_api_key(ops_key)}:{client_ip}"
    client_ip = extract_client_ip(request, trusted_proxy_ips=trusted_proxy_ips)
    return f"ip:{client_ip}"


def is_protected_api_path(path: str) -> bool:
    return path.startswith("/api/v1/")


def normalize_rate_limit_path(method: str, path: str) -> str:
    upper_method = method.upper()
    if path.startswith("/api/v1/payments/") and upper_method == "GET":
        return f"{upper_method}:/api/v1/payments/*"
    if path.startswith("/api/v1/ops") or path == "/metrics":
        return f"{upper_method}:/api/v1/ops/*"
    return f"{upper_method}:{path}"


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Sliding-window rate limits and Redis brute-force protection."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        enabled: bool = True,
        counter: RateLimitStore | None = None,
        brute_force: MemoryBruteForceGuard | RedisBruteForceGuard | None = None,
        trusted_proxy_ips: str = "",
        redis_url: str = "",
        production: bool = False,
    ) -> None:
        super().__init__(app)
        self._enabled = enabled
        self._counter = counter or create_rate_limit_store(
            redis_url=redis_url,
            production=production,
        )
        self._brute_force = brute_force or create_brute_force_guard(
            redis_url=redis_url,
            production=production,
            max_failures=BRUTE_FORCE_MAX_FAILURES,
            block_seconds=BRUTE_FORCE_BLOCK_SECONDS,
        )
        self._trusted_proxy_ips = trusted_proxy_ips

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        if not self._enabled:
            return await call_next(request)

        path = request.url.path
        client_ip = extract_client_ip(request, trusted_proxy_ips=self._trusted_proxy_ips)

        if await self._brute_force.is_blocked(client_ip):
            retry_after = int(await self._brute_force.block_remaining_seconds(client_ip)) or 1
            logger.warning(
                "ip_blocked",
                extra=build_log_extra(
                    event_type="security.ip_blocked",
                    client_ip=client_ip,
                    path=path,
                    method=request.method,
                    retry_after_seconds=retry_after,
                ),
            )
            return JSONResponse(
                status_code=429,
                content={"detail": "Too many failed authentication attempts"},
                headers={"Retry-After": str(retry_after)},
            )

        rule = resolve_rate_limit_rule(request.method, path)
        if rule is not None:
            rate_key = build_rate_limit_key(
                request,
                rule,
                trusted_proxy_ips=self._trusted_proxy_ips,
            )
            limit_path = normalize_rate_limit_path(request.method, path)
            allowed = await self._counter.allow(
                f"{limit_path}:{rate_key}",
                limit=rule.max_requests,
                window_seconds=rule.window_seconds,
            )
            if not allowed:
                retry_after = int(rule.window_seconds) or 1
                logger.warning(
                    "rate_limit_exceeded",
                    extra=build_log_extra(
                        event_type="security.rate_limit_exceeded",
                        client_ip=client_ip,
                        path=path,
                        method=request.method,
                        rate_limit_key=rate_key,
                        window_seconds=rule.window_seconds,
                        max_requests=rule.max_requests,
                    ),
                )
                return JSONResponse(
                    status_code=429,
                    content={"detail": "Rate limit exceeded"},
                    headers={"Retry-After": str(retry_after)},
                )

        response = await call_next(request)

        if response.status_code == 401 and is_protected_api_path(path) and not is_exempt_path(path):
            blocked = await self._brute_force.record_auth_failure(client_ip)
            logger.warning(
                "brute_force_detected",
                extra=build_log_extra(
                    event_type="security.brute_force_detected",
                    client_ip=client_ip,
                    path=path,
                    method=request.method,
                ),
            )
            if blocked:
                retry_after = int(BRUTE_FORCE_BLOCK_SECONDS)
                logger.warning(
                    "ip_blocked",
                    extra=build_log_extra(
                        event_type="security.ip_blocked",
                        client_ip=client_ip,
                        path=path,
                        method=request.method,
                        retry_after_seconds=retry_after,
                    ),
                )

        return response


# Re-export for unit tests.
BruteForceGuard = MemoryBruteForceGuard
SlidingWindowCounter = MemoryRateLimitStore
