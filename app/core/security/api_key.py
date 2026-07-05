import hashlib
import secrets
from typing import Final

from app.core.security.secret_strength import (
    MIN_API_KEY_LENGTH_PRODUCTION,
    has_forbidden_secret_prefix,
    is_weak_secret,
    validate_secret_strength,
)

FORBIDDEN_API_KEYS: Final[frozenset[str]] = frozenset(
    {
        "",
        "changeme",
        "change-me",
        "test",
        "api_key",
        "secret",
        "password",
        "123456",
    },
)

MIN_API_KEY_LENGTH: Final[int] = 8


def _is_production_env(app_env: str) -> bool:
    return app_env.strip().lower() in {"production", "prod"}


def is_api_key_valid(api_key: str, *, app_env: str) -> bool:
    normalized = api_key.strip()
    if not normalized:
        return False
    if normalized.lower() in FORBIDDEN_API_KEYS:
        return False
    if has_forbidden_secret_prefix(normalized):
        return False
    if is_weak_secret(normalized):
        return False

    min_length = (
        MIN_API_KEY_LENGTH_PRODUCTION if _is_production_env(app_env) else MIN_API_KEY_LENGTH
    )
    return len(normalized) >= min_length


def hash_api_key(api_key: str) -> str:
    """Stable SHA-256 digest for scoping idempotency and audit."""
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()


def verify_api_key_match(provided: str, expected: str) -> bool:
    return secrets.compare_digest(provided, expected)


def validate_api_key_config(api_key: str, app_env: str) -> None:
    min_length = (
        MIN_API_KEY_LENGTH_PRODUCTION if _is_production_env(app_env) else MIN_API_KEY_LENGTH
    )
    validate_secret_strength(
        api_key,
        field_name="API_KEY",
        min_length=min_length,
        app_env=app_env,
    )
