from __future__ import annotations

from urllib.parse import unquote, urlparse

from app.core.security.secret_strength import (
    MIN_REDIS_PASSWORD_LENGTH_PRODUCTION,
    validate_secret_strength,
)


def redis_url_password(redis_url: str) -> str:
    parsed = urlparse(redis_url)
    if not parsed.password:
        return ""
    return unquote(parsed.password)


def redis_url_has_password(redis_url: str) -> bool:
    return bool(redis_url_password(redis_url))


def validate_redis_password(redis_url: str, *, app_env: str) -> None:
    password = redis_url_password(redis_url)
    if not password.strip():
        raise ValueError("REDIS_URL must include authentication in production")
    validate_secret_strength(
        password,
        field_name="REDIS_PASSWORD",
        min_length=MIN_REDIS_PASSWORD_LENGTH_PRODUCTION,
        app_env=app_env,
    )
