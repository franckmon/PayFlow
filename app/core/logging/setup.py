import logging
import sys

from pythonjsonlogger.json import JsonFormatter

from app.core.logging.context import StructuredContextFilter, service_name_var
from app.core.logging.sanitizer import SensitiveDataFilter


def setup_logging(*, debug: bool = False, service_name: str = "api") -> None:
    service_name_var.set(service_name)
    log_level = logging.DEBUG if debug else logging.INFO

    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(StructuredContextFilter())
    handler.addFilter(SensitiveDataFilter())
    handler.setFormatter(
        JsonFormatter(
            "%(timestamp)s %(name)s %(levelname)s %(message)s "
            "%(correlation_id)s %(payment_id)s %(event_type)s %(service_name)s",
            rename_fields={"asctime": "timestamp", "levelname": "level"},
            defaults={
                "correlation_id": None,
                "payment_id": None,
                "event_type": None,
                "service_name": service_name,
            },
        )
    )

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(log_level)
