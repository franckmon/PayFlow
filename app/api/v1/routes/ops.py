import uuid
from typing import Any, cast

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    get_client_ip,
    get_correlation_id,
    get_ops_key_hash,
)
from app.api.v1.schemas.errors import ErrorDetail
from app.core.config import get_settings
from app.core.logger import logger
from app.core.logging.context import build_log_extra
from app.core.middleware.ops_cooldown import get_ops_cooldown_store
from app.db.session import get_session
from app.infrastructure.rabbitmq_ops import RabbitMqOps
from app.repositories.outbox_repository import OutboxRepository
from app.repositories.webhook_outbox_repository import WebhookOutboxRepository
from app.services.audit_service import AuditService
from app.services.metrics_service import MetricsService
from app.services.trace_service import PaymentTraceService

router = APIRouter(
    prefix="/ops",
    tags=["operations"],
)


async def _audit_ops_action(
    session: AsyncSession,
    *,
    request: Request,
    action: str,
    resource_type: str,
    resource_id: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    audit = AuditService(session)
    await audit.log(
        action=action,
        actor_type="ops_key",
        actor_hash=get_ops_key_hash(request),
        resource_type=resource_type,
        resource_id=resource_id,
        correlation_id=get_correlation_id(request),
        client_ip=get_client_ip(request),
        details=details or {},
    )


async def _enforce_ops_cooldown(request: Request, action: str) -> None:
    settings = get_settings()
    allowed = await get_ops_cooldown_store(settings.REDIS_URL).check(
        action,
        get_ops_key_hash(request),
        cooldown_seconds=settings.OPS_ACTION_COOLDOWN_SECONDS,
    )
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail=f"Ops action '{action}' is in cooldown",
            headers={"Retry-After": str(int(settings.OPS_ACTION_COOLDOWN_SECONDS))},
        )


@router.get(
    "/metrics",
    summary="Operational metrics",
    description=(
        "Aggregated health metrics: pending payments, ambiguous count, outbox lag, "
        "DLQ depth, webhook failures. Requires `X-Ops-Key`."
    ),
    responses={401: {"description": "Missing or invalid X-Ops-Key"}},
)
async def get_metrics(
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> dict[str, object]:
    settings = get_settings()
    metrics = await MetricsService(
        session,
        stale_pending_seconds=settings.RECONCILIATION_STALE_PENDING_SECONDS,
    ).collect()
    logger.info(
        "metrics_collected",
        extra=build_log_extra(
            event_type="ops.metrics_collected",
            **{k: v for k, v in metrics.items() if isinstance(v, (int, float))},
        ),
    )
    await _audit_ops_action(
        session,
        request=request,
        action="ops.metrics_collected",
        resource_type="metrics",
        details={"keys": list(metrics.keys())},
    )
    await session.commit()
    return metrics


@router.get(
    "/outbox",
    summary="Outbox status counts",
    description="Count of outbox events grouped by status (pending, processing, sent, failed).",
    responses={401: {"description": "Missing or invalid X-Ops-Key"}},
)
async def get_outbox_stats(
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> dict[str, int]:
    repo = OutboxRepository(session)
    counts = await repo.count_by_status()
    logger.info(
        "outbox_inspection",
        extra=build_log_extra(event_type="ops.outbox_inspection", **counts),
    )
    await _audit_ops_action(
        session,
        request=request,
        action="ops.outbox_inspection",
        resource_type="outbox",
        details=counts,
    )
    await session.commit()
    return counts


@router.get(
    "/queues",
    summary="RabbitMQ queue depths",
    description="Message counts for main queue and DLQ.",
    responses={401: {"description": "Missing or invalid X-Ops-Key"}},
)
async def get_queue_stats(
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> dict[str, int]:
    depths = await RabbitMqOps().get_queue_depths()
    logger.info(
        "queue_inspection",
        extra=build_log_extra(event_type="ops.queue_inspection", **depths),
    )
    await _audit_ops_action(
        session,
        request=request,
        action="ops.queue_inspection",
        resource_type="queue",
        details=depths,
    )
    await session.commit()
    return depths


@router.get(
    "/dlq",
    summary="Inspect DLQ messages",
    description="Peek at messages in the dead-letter queue without consuming them.",
    responses={401: {"description": "Missing or invalid X-Ops-Key"}},
)
async def inspect_dlq(
    request: Request,
    session: AsyncSession = Depends(get_session),
    limit: int = Query(default=20, ge=1, le=100, description="Maximum messages to return"),
) -> list[dict[str, Any]]:
    messages = await RabbitMqOps().peek_dlq_messages(limit=limit)
    logger.info(
        "dlq_inspection",
        extra=build_log_extra(
            event_type="ops.dlq_inspection",
            message_count=len(messages),
        ),
    )
    await _audit_ops_action(
        session,
        request=request,
        action="ops.dlq_inspection",
        resource_type="dlq",
        details={"message_count": len(messages), "limit": limit},
    )
    await session.commit()
    return [
        {
            "payment_id": message.body.get("payment_id"),
            "reason": message.reason,
            "correlation_id": message.body.get("correlation_id"),
        }
        for message in messages
    ]


@router.post(
    "/dlq/replay",
    summary="Replay DLQ messages",
    description=(
        "Move messages from DLQ back to the main processing queue. "
        "Use after investigating poison messages. At-least-once semantics apply."
    ),
    responses={
        401: {"description": "Missing or invalid X-Ops-Key"},
        200: {"description": "Number of messages replayed"},
    },
)
async def replay_dlq(
    request: Request,
    session: AsyncSession = Depends(get_session),
    limit: int = Query(default=1, ge=1, le=50, description="Maximum messages to replay"),
) -> dict[str, int]:
    await _enforce_ops_cooldown(request, "dlq_replay")
    replayed = await RabbitMqOps().replay_dlq_messages(limit=limit)
    logger.warning(
        "dlq_replay",
        extra=build_log_extra(
            event_type="ops.dlq_replay",
            replayed_count=replayed,
        ),
    )
    await _audit_ops_action(
        session,
        request=request,
        action="ops.dlq_replay",
        resource_type="dlq",
        details={"replayed": replayed, "limit": limit},
    )
    await session.commit()
    return {"replayed": replayed}


@router.post(
    "/outbox/replay-failed",
    summary="Reset failed outbox events",
    description="Move failed outbox events back to pending for dispatcher retry.",
    responses={
        401: {"description": "Missing or invalid X-Ops-Key"},
        200: {"description": "Number of failed outbox events reset to pending"},
    },
)
async def replay_failed_outbox(
    request: Request,
    limit: int = Query(default=10, ge=1, le=100),
    session: AsyncSession = Depends(get_session),
) -> dict[str, int]:
    await _enforce_ops_cooldown(request, "outbox_replay_failed")
    settings = get_settings()
    async with session.begin():
        repo = OutboxRepository(session)
        recovered = await repo.recover_failed_events(
            limit=limit,
            cooldown_seconds=settings.FAILED_RECOVERY_COOLDOWN_SECONDS,
        )
        await _audit_ops_action(
            session,
            request=request,
            action="ops.outbox_failed_replay",
            resource_type="outbox",
            details={"recovered": recovered, "limit": limit},
        )
    logger.warning(
        "outbox_failed_replay",
        extra=build_log_extra(
            event_type="ops.outbox_failed_replay",
            recovered_count=recovered,
        ),
    )
    return {"recovered": recovered}


@router.get(
    "/webhook-outbox",
    summary="Webhook outbox status counts",
    description="Count of webhook outbox events grouped by status.",
    responses={401: {"description": "Missing or invalid X-Ops-Key"}},
)
async def get_webhook_outbox_stats(
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> dict[str, int]:
    repo = WebhookOutboxRepository(session)
    counts = await repo.count_by_status()
    logger.info(
        "webhook_outbox_inspection",
        extra=build_log_extra(event_type="ops.webhook_outbox_inspection", **counts),
    )
    await _audit_ops_action(
        session,
        request=request,
        action="ops.webhook_outbox_inspection",
        resource_type="webhook_outbox",
        details=counts,
    )
    await session.commit()
    return counts


@router.post(
    "/webhook-outbox/replay-failed",
    summary="Reset failed webhook outbox events",
    description="Move failed webhook outbox events back to pending for redelivery.",
    responses={
        401: {"description": "Missing or invalid X-Ops-Key"},
        200: {"description": "Number of failed webhook outbox events reset to pending"},
    },
)
async def replay_failed_webhook_outbox(
    request: Request,
    limit: int = Query(default=10, ge=1, le=100),
    session: AsyncSession = Depends(get_session),
) -> dict[str, int]:
    await _enforce_ops_cooldown(request, "webhook_outbox_replay_failed")
    settings = get_settings()
    async with session.begin():
        repo = WebhookOutboxRepository(session)
        recovered = await repo.recover_failed_events(
            limit=limit,
            cooldown_seconds=settings.FAILED_RECOVERY_COOLDOWN_SECONDS,
        )
        await _audit_ops_action(
            session,
            request=request,
            action="ops.webhook_outbox_failed_replay",
            resource_type="webhook_outbox",
            details={"recovered": recovered, "limit": limit},
        )
    logger.warning(
        "webhook_outbox_failed_replay",
        extra=build_log_extra(
            event_type="ops.webhook_outbox_failed_replay",
            recovered_count=recovered,
        ),
    )
    return {"recovered": recovered}


@router.get(
    "/payments/{payment_id}/trace",
    summary="Payment pipeline trace",
    description=(
        "End-to-end trace of a payment through API, outbox, consumer, and webhook stages. "
        "Useful for investigating stuck payments."
    ),
    responses={
        401: {"description": "Missing or invalid X-Ops-Key"},
        404: {
            "description": "Payment not found",
            "model": ErrorDetail,
        },
    },
)
async def get_payment_trace(
    payment_id: uuid.UUID,
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> dict[str, object]:
    trace = await PaymentTraceService(session).get_payment_trace(payment_id)
    stages = cast(dict[str, bool], trace["stages"])
    if not stages["api_payment_created"]:
        raise HTTPException(status_code=404, detail="Payment not found")

    logger.info(
        "payment_trace_inspection",
        extra=build_log_extra(
            event_type="ops.payment_trace",
            payment_id=str(payment_id),
            trace_complete=trace["trace_complete"],
        ),
    )
    await _audit_ops_action(
        session,
        request=request,
        action="ops.payment_trace",
        resource_type="payment",
        resource_id=str(payment_id),
        details={"trace_complete": trace["trace_complete"]},
    )
    await session.commit()
    return trace
