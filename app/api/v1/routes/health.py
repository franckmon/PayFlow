from fastapi import APIRouter, Response

from app.core.config import get_settings
from app.core.health.checks import check_database, check_rabbitmq, check_redis

router = APIRouter(tags=["health"])


@router.get(
    "/live",
    summary="Liveness probe",
    description="Public liveness probe. Returns 200 when the process is running",
)
async def liveness_probe() -> dict[str, str]:
    return {"status": "ok"}


@router.get(
    "/ready",
    summary="Readiness probe",
    description=(
        "Readiness probe. Checks PostgreSQL, RabbitMQ, and Redis connectivity. "
        "Returns **503** with `status: degraded` when any dependency is unavailable"
    ),
)
async def readiness_probe(response: Response) -> dict[str, object]:
    db_ok = await check_database()
    rabbitmq_ok = await check_rabbitmq()
    settings = get_settings()
    redis_ok = True
    if settings.portfolio_extensions_enabled:
        redis_ok = await check_redis()
    healthy = db_ok and rabbitmq_ok and redis_ok

    if not healthy:
        response.status_code = 503

    redis_part = (
        {"redis": "ok" if redis_ok else "error"} if settings.portfolio_extensions_enabled else {}
    )

    return {
        "status": "ok" if healthy else "degraded",
        "checks": {
            "database": "ok" if db_ok else "error",
            "rabbitmq": "ok" if rabbitmq_ok else "error",
            **redis_part,
        },
    }


@router.get(
    "/health",
    summary="Health check (legacy liveness)",
    description=(
        "Backward-compatible liveness alias for `/live`. "
        "Does **not** check database or RabbitMQ — use `/ready` for dependency checks."
    ),
)
async def health_check() -> dict[str, str]:
    return {"status": "ok"}
