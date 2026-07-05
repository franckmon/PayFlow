import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logger import logger
from app.core.logging.context import bind_log_context, build_log_extra
from app.enums import Currency
from app.models.payment import Payment
from app.repositories import OutboxRepository, PaymentRepository
from app.services.audit_service import AuditService
from app.services.idempotency import (
    IdempotencyConflictError,
    assert_idempotent_request_matches,
)


@dataclass(frozen=True)
class PaymentCreateResult:
    payment: Payment
    created: bool


class PaymentService:
    """Orchestrates payment persistence and outbox event creation."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._payment_repo = PaymentRepository(session)
        self._outbox_repo = OutboxRepository(session)
        self._audit = AuditService(session)

    async def create_payment(
        self,
        *,
        amount: Decimal,
        currency: Currency,
        description: str,
        metadata: dict[str, Any],
        webhook_url: str,
        idempotency_key: str,
        api_key_hash: str,
        request_id: str | None = None,
        client_ip: str | None = None,
    ) -> PaymentCreateResult:
        bind_log_context(correlation_id=request_id)

        existing = await self._payment_repo.get_payment_by_idempotency_key(
            idempotency_key,
            api_key_hash=api_key_hash,
        )
        if existing is not None:
            assert_idempotent_request_matches(
                existing,
                amount=amount,
                currency=currency,
                webhook_url=webhook_url,
                description=description,
                metadata=metadata,
            )
            bind_log_context(payment_id=str(existing.id))
            await self._ensure_outbox_event(existing, request_id)
            logger.info(
                "idempotency_hit",
                extra=build_log_extra(
                    correlation_id=request_id,
                    event_type="payment.idempotency_hit",
                    idempotency_key=idempotency_key,
                    payment_id=str(existing.id),
                ),
            )
            return PaymentCreateResult(payment=existing, created=False)

        logger.info(
            "idempotency_miss",
            extra=build_log_extra(
                correlation_id=request_id,
                event_type="payment.idempotency_miss",
                idempotency_key=idempotency_key,
            ),
        )

        try:
            payment = await self._payment_repo.create_payment(
                amount=amount,
                currency=currency,
                description=description,
                metadata=metadata,
                idempotency_key=idempotency_key,
                webhook_url=webhook_url,
                api_key_hash=api_key_hash,
            )
            await self._outbox_repo.create_event(
                event_type="payment.created",
                payload=self._build_outbox_payload(payment, request_id),
                payment_id=payment.id,
                correlation_id=request_id or str(payment.id),
            )
            await self._audit.log(
                action="payment.created",
                actor_type="api_key",
                actor_hash=api_key_hash,
                resource_type="payment",
                resource_id=str(payment.id),
                correlation_id=request_id,
                client_ip=client_ip,
                details={"status": payment.status.value, "created": True},
            )
            await self._session.commit()

            bind_log_context(payment_id=str(payment.id))
            logger.info(
                "payment_created",
                extra=build_log_extra(
                    correlation_id=request_id,
                    event_type="payment.created",
                    idempotency_key=idempotency_key,
                    payment_id=str(payment.id),
                ),
            )
            return PaymentCreateResult(payment=payment, created=True)

        except IntegrityError:
            await self._session.rollback()
            raced = await self._payment_repo.get_payment_by_idempotency_key(
                idempotency_key,
                api_key_hash=api_key_hash,
            )
            if raced is not None:
                try:
                    assert_idempotent_request_matches(
                        raced,
                        amount=amount,
                        currency=currency,
                        webhook_url=webhook_url,
                        description=description,
                        metadata=metadata,
                    )
                except IdempotencyConflictError:
                    raise
                await self._ensure_outbox_event(raced, request_id)
                logger.info(
                    "idempotency_hit",
                    extra=build_log_extra(
                        correlation_id=request_id,
                        event_type="payment.idempotency_hit",
                        idempotency_key=idempotency_key,
                        payment_id=str(raced.id),
                    ),
                )
                return PaymentCreateResult(payment=raced, created=False)
            logger.exception(
                "transaction_failure",
                extra=build_log_extra(
                    correlation_id=request_id,
                    event_type="payment.transaction_failure",
                    idempotency_key=idempotency_key,
                ),
            )
            raise

        except SQLAlchemyError:
            await self._session.rollback()
            logger.exception(
                "transaction_failure",
                extra=build_log_extra(
                    correlation_id=request_id,
                    event_type="payment.transaction_failure",
                    idempotency_key=idempotency_key,
                ),
            )
            raise

    async def get_payment(
        self,
        payment_id: uuid.UUID,
        *,
        api_key_hash: str,
    ) -> Payment | None:
        return await self._payment_repo.get_payment_by_id_for_api_key(
            payment_id,
            api_key_hash=api_key_hash,
        )

    async def _ensure_outbox_event(
        self,
        payment: Payment,
        request_id: str | None,
    ) -> None:
        correlation_id = request_id or str(payment.id)
        created = await self._outbox_repo.ensure_payment_created_event(
            payment_id=payment.id,
            payload=self._build_outbox_payload(payment, request_id),
            correlation_id=correlation_id,
        )
        if created:
            await self._session.commit()

    @staticmethod
    def _build_outbox_payload(
        payment: Payment,
        correlation_id: str | None = None,
    ) -> dict[str, Any]:
        corr = correlation_id or str(payment.id)
        return {
            "payment_id": str(payment.id),
            "correlation_id": corr,
            "amount": str(payment.amount),
            "currency": payment.currency.value,
            "description": payment.description,
            "metadata": payment.payment_metadata,
            "status": payment.status.value,
            "idempotency_key": payment.idempotency_key,
            "webhook_url": payment.webhook_url,
            "created_at": payment.created_at.isoformat(),
        }
