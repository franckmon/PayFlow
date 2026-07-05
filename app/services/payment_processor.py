import uuid
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.domain.payment_transitions import TERMINAL_PAYMENT_STATUSES
from app.core.logger import logger
from app.core.logging.context import bind_log_context, build_log_extra
from app.models.payment import Payment
from app.repositories.payment_repository import PaymentRepository
from app.repositories.webhook_outbox_repository import WebhookOutboxRepository
from app.services.audit_service import AuditService
from app.services.payment_gateway import (
    PaymentGateway,
    PaymentGatewayNetworkError,
    PaymentGatewayTimeoutError,
    PaymentResult,
)
from app.services.webhook_service import WebhookService


class PaymentNotFoundError(Exception):
    pass


class AmbiguousPaymentError(Exception):
    """PSP outcome unknown (optional enhancement)."""


@dataclass(frozen=True)
class PaymentProcessResult:
    payment: Payment
    skipped: bool
    status_changed: bool
    webhook_delivered: bool


class PaymentProcessor:
    """Processes a payment message: charge simulation, status update, webhook."""

    def __init__(
        self,
        session: AsyncSession,
        gateway: PaymentGateway,
        *,
        webhook_service: WebhookService | None = None,
    ) -> None:
        self._session = session
        self._gateway = gateway
        self._webhook_service = webhook_service or WebhookService()
        self._payment_repo = PaymentRepository(session)
        self._webhook_repo = WebhookOutboxRepository(session)
        self._audit = AuditService(session)

    async def process(
        self,
        payment_id: uuid.UUID,
        *,
        correlation_id: str | None = None,
    ) -> PaymentProcessResult:
        corr = correlation_id or str(payment_id)
        bind_log_context(payment_id=str(payment_id), correlation_id=corr)

        payment = await self._payment_repo.get_payment_by_id_for_update(payment_id)
        if payment is None:
            raise PaymentNotFoundError()

        if payment.status in TERMINAL_PAYMENT_STATUSES:
            return await self._finalize_terminal_duplicate(payment, correlation_id=corr)

        logger.info(
            "payment_processing_started",
            extra=build_log_extra(
                event_type="consumer.payment_processing_started",
                payment_id=str(payment_id),
            ),
        )

        settings = get_settings()
        try:
            charge_result = await self._gateway.charge(payment)
        except (PaymentGatewayTimeoutError, PaymentGatewayNetworkError) as exc:
            if settings.portfolio_extensions_enabled:
                await self._payment_repo.mark_ambiguous(payment_id)
                await self._session.commit()
                logger.warning(
                    "payment_ambiguous",
                    extra=build_log_extra(
                        event_type="consumer.payment_ambiguous",
                        payment_id=str(payment_id),
                        error=str(exc),
                    ),
                )
                raise AmbiguousPaymentError(str(exc)) from exc
            raise

        return await self._apply_charge_result(
            payment_id,
            charge_result,
            correlation_id=corr,
        )

    async def _apply_charge_result(
        self,
        payment_id: uuid.UUID,
        charge_result: PaymentResult,
        *,
        correlation_id: str,
    ) -> PaymentProcessResult:
        updated, changed = await self._payment_repo.transition_payment_status(
            payment_id,
            charge_result.status,
        )
        if updated is None:
            raise PaymentNotFoundError()

        if not changed:
            return await self._finalize_terminal_duplicate(updated, correlation_id=correlation_id)

        await self._payment_repo.clear_ambiguous(payment_id)
        settings = get_settings()

        if settings.webhook_outbox_enabled:
            webhook = await self._webhook_repo.enqueue(
                payment=updated,
                payment_status=updated.status,
                correlation_id=correlation_id,
            )
            await self._audit.log(
                action="payment.status_changed",
                actor_type="system",
                actor_hash="system",
                resource_type="payment",
                resource_id=str(payment_id),
                correlation_id=correlation_id,
                details={"status": updated.status.value},
            )
            await self._session.commit()
            webhook_delivered = webhook is not None
        else:
            await self._audit.log(
                action="payment.status_changed",
                actor_type="system",
                actor_hash="system",
                resource_type="payment",
                resource_id=str(payment_id),
                correlation_id=correlation_id,
                details={"status": updated.status.value},
            )
            await self._session.commit()
            webhook_delivered = await self._webhook_service.deliver(updated)

        logger.info(
            "payment_processed",
            extra=build_log_extra(
                event_type="consumer.payment_processed",
                payment_id=str(payment_id),
                status=updated.status.value,
                webhook_delivered=webhook_delivered,
            ),
        )
        return PaymentProcessResult(
            payment=updated,
            skipped=False,
            status_changed=True,
            webhook_delivered=webhook_delivered,
        )

    async def _finalize_terminal_duplicate(
        self,
        payment: Payment,
        *,
        correlation_id: str,
    ) -> PaymentProcessResult:
        settings = get_settings()
        payment_id = payment.id

        if settings.webhook_outbox_enabled:
            webhook = await self._webhook_repo.ensure_enqueued(
                payment=payment,
                correlation_id=correlation_id,
            )
            if webhook is not None:
                await self._session.commit()
            else:
                await self._session.rollback()
            webhook_delivered = webhook is not None
        else:
            await self._session.rollback()
            webhook_delivered = False

        refreshed = await self._payment_repo.get_payment_by_id(payment_id)
        result_payment = refreshed if refreshed is not None else payment

        logger.info(
            "duplicate_delivery_skipped",
            extra=build_log_extra(
                event_type="consumer.duplicate_delivery_skipped",
                payment_id=str(payment_id),
                status=payment.status.value,
                webhook_recovered=webhook_delivered,
            ),
        )
        return PaymentProcessResult(
            payment=result_payment,
            skipped=True,
            status_changed=False,
            webhook_delivered=webhook_delivered,
        )
