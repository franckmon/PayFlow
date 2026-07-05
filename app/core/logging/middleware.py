import time
import uuid
from collections.abc import Awaitable, Callable

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from app.core.logger import logger
from app.core.logging.context import bind_log_context, build_log_extra


def _resolve_correlation_id(request: Request) -> str:
    incoming = request.headers.get("X-Correlation-Id", "").strip()
    if incoming:
        try:
            return str(uuid.UUID(incoming))
        except ValueError:
            pass
    return str(uuid.uuid4())


class RequestLoggingMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        correlation_id = _resolve_correlation_id(request)
        request.state.correlation_id = correlation_id
        request.state.request_id = correlation_id
        bind_log_context(correlation_id=correlation_id)
        start = time.perf_counter()

        logger.info(
            "request_received",
            extra=build_log_extra(
                event_type="api.request_received",
                method=request.method,
                path=request.url.path,
            ),
        )

        response = await call_next(request)
        duration_ms = round((time.perf_counter() - start) * 1000, 2)
        response.headers["X-Correlation-Id"] = correlation_id

        logger.info(
            "request_completed",
            extra=build_log_extra(
                event_type="api.request_completed",
                method=request.method,
                path=request.url.path,
                status_code=response.status_code,
                duration_ms=duration_ms,
            ),
        )

        return response
