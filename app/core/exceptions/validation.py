from __future__ import annotations

from fastapi import Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse


async def handle_request_validation_error(
    request: Request,
    exc: RequestValidationError,
    *,
    production: bool,
) -> JSONResponse:
    if production:
        return JSONResponse(
            status_code=422,
            content={"detail": "Invalid request payload"},
        )
    return await request_validation_exception_handler(request, exc)
