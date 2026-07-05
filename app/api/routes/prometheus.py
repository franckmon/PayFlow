from __future__ import annotations

from fastapi import APIRouter, Depends, Response

from app.api.deps import verify_ops_key, verify_ops_network_access
from app.core.config import get_settings
from app.db.session import async_session_factory
from app.infrastructure.rabbitmq_ops import RabbitMqOps
from app.services.metrics_service import MetricsService

router = APIRouter(
    tags=["metrics"],
    dependencies=[Depends(verify_ops_network_access), Depends(verify_ops_key)],
)


def _format_metric(name: str, value: int | float, labels: dict[str, str] | None = None) -> str:
    if labels:
        label_str = ",".join(f'{k}="{v}"' for k, v in labels.items())
        return f"payflow_{name}{{{label_str}}} {value}"
    return f"payflow_{name} {value}"


@router.get(
    "/metrics",
    summary="Prometheus metrics",
    description=(
        "Prometheus text exposition for queue depths and payment pipeline metrics. "
        "Requires `X-Ops-Key` and ops network access."
    ),
)
async def prometheus_metrics() -> Response:
    settings = get_settings()
    lines: list[str] = []

    async with async_session_factory() as session:
        metrics = await MetricsService(
            session,
            stale_pending_seconds=settings.RECONCILIATION_STALE_PENDING_SECONDS,
        ).collect()
        for key, value in metrics.items():
            if isinstance(value, (int, float)):
                lines.append(_format_metric(key, value))

    try:
        depths = await RabbitMqOps().get_queue_depths()
        for queue_name, depth in depths.items():
            lines.append(_format_metric("queue_depth", depth, {"queue": queue_name}))
    except Exception:
        lines.append(_format_metric("queue_depth_scrape_error", 1))

    body = "\n".join(lines) + "\n"
    return Response(content=body, media_type="text/plain; version=0.0.4; charset=utf-8")
