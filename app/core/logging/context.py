import contextvars
import logging
from typing import Any

correlation_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "correlation_id",
    default=None,
)
payment_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "payment_id",
    default=None,
)
event_type_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "event_type",
    default=None,
)
service_name_var: contextvars.ContextVar[str] = contextvars.ContextVar(
    "service_name",
    default="unknown",
)


class StructuredContextFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        for field, var in (
            ("correlation_id", correlation_id_var),
            ("payment_id", payment_id_var),
            ("event_type", event_type_var),
            ("service_name", service_name_var),
        ):
            if not hasattr(record, field) or getattr(record, field) is None:
                value = var.get()
                if value is not None:
                    setattr(record, field, value)
        return True


def bind_log_context(**kwargs: Any) -> None:
    if "correlation_id" in kwargs and kwargs["correlation_id"] is not None:
        correlation_id_var.set(kwargs["correlation_id"])
    if "payment_id" in kwargs and kwargs["payment_id"] is not None:
        payment_id_var.set(kwargs["payment_id"])
    if "event_type" in kwargs and kwargs["event_type"] is not None:
        event_type_var.set(kwargs["event_type"])


def build_log_extra(**kwargs: Any) -> dict[str, Any]:
    extra = {k: v for k, v in kwargs.items() if v is not None}
    for field, var in (
        ("correlation_id", correlation_id_var),
        ("payment_id", payment_id_var),
        ("event_type", event_type_var),
        ("service_name", service_name_var),
    ):
        if field not in extra:
            value = var.get()
            if value is not None:
                extra[field] = value
    return extra
