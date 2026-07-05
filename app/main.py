from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from app.api.routes.prometheus import router as prometheus_router
from app.api.v1.router import build_api_v1_router
from app.api.v1.routes.health import router as health_router
from app.core.config import get_settings
from app.core.exceptions.validation import handle_request_validation_error
from app.core.logger import logger
from app.core.logging.context import build_log_extra
from app.core.logging.middleware import RequestLoggingMiddleware
from app.core.logging.setup import setup_logging
from app.core.middleware.body_size_limit import BodySizeLimitMiddleware
from app.core.middleware.rate_limit import RateLimitMiddleware
from app.core.middleware.security_headers import SecurityHeadersMiddleware
from app.infrastructure.http_client import close_http_client
from app.infrastructure.redis_client import close_redis_client, init_redis_for_app
from app.services.idempotency import IdempotencyConflictError

OPENAPI_DESCRIPTION = """
PayFlow — asynchronous payment processing API.

## Authentication

- **Business API** (`/api/v1/payments`): header `X-API-Key`
- **Ops API** (`/api/v1/ops/*`): header `X-Ops-Key`

## Idempotency

`POST /payments` requires `X-Idempotency-Key`. Repeating the same key with
identical payload returns **200** with the existing payment. Payload mismatch → **409**.

## Reliability

Payment creation persists payment + outbox atomically. Processing is asynchronous.
RabbitMQ and webhook delivery are **at-least-once** — not exactly-once.

## Tracing

Every response includes `X-Correlation-Id` for cross-service log correlation.
"""


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Configure logging on startup and emit lifecycle events."""
    settings = get_settings()
    is_ext = settings.portfolio_extensions_enabled
    is_prod = settings.is_production
    no_redis = not settings.REDIS_URL.strip()
    if is_ext and is_prod and no_redis:
        raise RuntimeError("REDIS_URL is required in production")
    if settings.portfolio_extensions_enabled:
        await init_redis_for_app()
    logger.info(
        "application_startup",
        extra=build_log_extra(
            event_type="app.startup",
            app_name=settings.APP_NAME,
            app_env=settings.APP_ENV,
            version=settings.APP_VERSION,
        ),
    )
    yield
    await close_http_client()
    if settings.portfolio_extensions_enabled:
        await close_redis_client()
    logger.info(
        "application_shutdown",
        extra=build_log_extra(event_type="app.shutdown"),
    )


def create_app() -> FastAPI:
    """Build and configure the FastAPI application instance."""
    settings = get_settings()
    setup_logging(debug=settings.DEBUG, service_name="api")

    docs_url = "/docs" if not settings.is_production else None
    redoc_url = "/redoc" if not settings.is_production else None
    openapi_url = "/openapi.json" if not settings.is_production else None

    app = FastAPI(
        title=settings.APP_NAME,
        version=settings.APP_VERSION,
        description=OPENAPI_DESCRIPTION,
        debug=settings.DEBUG,
        lifespan=lifespan,
        docs_url=docs_url,
        redoc_url=redoc_url,
        openapi_url=openapi_url,
        openapi_tags=[
            {
                "name": "health",
                "description": "Public liveness and dependency checks.",
            },
            {
                "name": "payments",
                "description": "Business payment API (requires `X-API-Key`).",
            },
            {
                "name": "operations",
                "description": "Operational endpoints (requires `X-Ops-Key`).",
            },
        ],
    )
    app.add_middleware(
        RateLimitMiddleware,
        enabled=settings.RATE_LIMIT_ENABLED and settings.portfolio_extensions_enabled,
        trusted_proxy_ips=settings.TRUSTED_PROXY_IPS,
        redis_url=settings.REDIS_URL,
        production=settings.is_production,
    )
    app.add_middleware(RequestLoggingMiddleware)
    app.add_middleware(
        SecurityHeadersMiddleware,
        enabled=settings.is_production,
    )
    app.add_middleware(BodySizeLimitMiddleware)
    app.include_router(health_router)
    if settings.portfolio_extensions_enabled:
        app.include_router(prometheus_router)
    app.include_router(
        build_api_v1_router(
            portfolio_extensions_enabled=settings.portfolio_extensions_enabled,
        )
    )

    @app.exception_handler(IdempotencyConflictError)
    async def idempotency_conflict_handler(
        _request: Request,
        exc: IdempotencyConflictError,
    ) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        return await handle_request_validation_error(
            request,
            exc,
            production=settings.is_production,
        )

    @app.exception_handler(SQLAlchemyError)
    async def database_error_handler(
        _request: Request,
        _exc: SQLAlchemyError,
    ) -> JSONResponse:
        logger.exception(
            "database_error",
            extra=build_log_extra(event_type="api.database_error"),
        )
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error"},
        )

    return app


app = create_app()
