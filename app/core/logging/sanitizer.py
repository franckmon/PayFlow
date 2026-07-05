import logging
import re
from typing import Any

SENSITIVE_KEY_PATTERN = re.compile(
    r"(api[_-]?key|authorization|password|secret|token|webhook)",
    re.IGNORECASE,
)

REDACTED = "***REDACTED***"


def _is_sensitive_key(key: str) -> bool:
    return bool(SENSITIVE_KEY_PATTERN.search(key))


def sanitize_log_value(key: str, value: Any) -> Any:
    if _is_sensitive_key(key):
        return REDACTED
    if isinstance(value, dict):
        return sanitize_log_extra(value)
    if isinstance(value, list):
        return [sanitize_log_value(key, item) for item in value]
    return value


def sanitize_log_extra(extra: dict[str, Any]) -> dict[str, Any]:
    return {key: sanitize_log_value(key, value) for key, value in extra.items()}


class SensitiveDataFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if hasattr(record, "__dict__"):
            for key, _value in list(record.__dict__.items()):
                if _is_sensitive_key(key):
                    setattr(record, key, REDACTED)
        return True
