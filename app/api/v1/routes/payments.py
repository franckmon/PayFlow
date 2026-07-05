import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response

from app.api.deps import (
    get_api_key_hash,
    get_client_ip,
    get_correlation_id,
    get_payment_service,
)
from app.api.v1.schemas.errors import ErrorDetail
from app.api.v1.schemas.payment import (
    PaymentCreateRequest,
    PaymentCreateResponse,
    PaymentResponse,
)
from app.services.idempotency import IdempotencyConflictError
from app.services.payment_service import PaymentService

router = APIRouter(prefix="/payments", tags=["payments"])


@router.post(
    "",
    status_code=202,
    summary="Create payment",
    description=(
        "Accept a new payment for asynchronous processing. "
        "Persists payment and outbox event in a single database transaction. "
        "Returns **202 Accepted** for new payments, **200 OK** when the "
        "idempotency key matches an existing payment with the same payload."
    ),
    responses={
        200: {
            "description": "Existing payment returned (idempotent replay)",
            "model": PaymentCreateResponse,
        },
        202: {
            "description": "Payment accepted for processing",
            "model": PaymentCreateResponse,
        },
        401: {"description": "Missing or invalid X-API-Key"},
        409: {
            "description": "Idempotency key reused with different request body",
            "model": ErrorDetail,
        },
        422: {"description": "Validation error (amount, currency, webhook_url, idempotency key)"},
        500: {"description": "Database error"},
    },
)
async def create_payment(
    request: Request,
    body: PaymentCreateRequest,
    response: Response,
    x_idempotency_key: str = Header(
        alias="X-Idempotency-Key",
        description="Client-provided idempotency key (1–255 characters)",
    ),
    service: PaymentService = Depends(get_payment_service),
    api_key_hash: str = Depends(get_api_key_hash),
    client_ip: str = Depends(get_client_ip),
) -> PaymentCreateResponse:
    correlation_id = get_correlation_id(request)

    if not x_idempotency_key.strip():
        raise HTTPException(status_code=422, detail="X-Idempotency-Key must not be empty")
    if len(x_idempotency_key) > 255:
        raise HTTPException(status_code=422, detail="X-Idempotency-Key is too long")

    try:
        result = await service.create_payment(
            amount=body.amount,
            currency=body.currency,
            description=body.description,
            metadata=body.metadata,
            webhook_url=str(body.webhook_url),
            idempotency_key=x_idempotency_key,
            api_key_hash=api_key_hash,
            request_id=correlation_id,
            client_ip=client_ip,
        )
    except IdempotencyConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    if not result.created:
        response.status_code = 200

    return PaymentCreateResponse.from_payment(result.payment)


@router.get(
    "/{payment_id}",
    status_code=200,
    summary="Get payment",
    description="Retrieve the current state of a payment by UUID.",
    responses={
        200: {"description": "Payment found", "model": PaymentResponse},
        401: {"description": "Missing or invalid X-API-Key"},
        404: {
            "description": "Payment not found",
            "model": ErrorDetail,
        },
    },
)
async def get_payment(
    payment_id: uuid.UUID,
    service: PaymentService = Depends(get_payment_service),
    api_key_hash: str = Depends(get_api_key_hash),
) -> PaymentResponse:
    payment = await service.get_payment(payment_id, api_key_hash=api_key_hash)
    if payment is None:
        raise HTTPException(status_code=404, detail="Payment not found")

    return PaymentResponse.from_payment(payment)
