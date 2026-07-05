from typing import Final

from app.core.security.secret_strength import (
    MIN_WEBHOOK_SECRET_LENGTH_PRODUCTION,
    has_forbidden_secret_prefix,
    is_weak_secret,
    validate_secret_strength,
)

FORBIDDEN_DEV_WEBHOOK_SECRETS: Final[frozenset[str]] = frozenset(
    {
        "dev-webhook-signing-secret-min-32-chars",
        "local-webhook-signing-secret-min-32-chars",
        "test-webhook-signing-secret-min-32-chars",
        "ci-test-webhook-signing-secret-min-32-chars",
        "changeme-webhook-signing-secret-min-32-chars",
    },
)


def _is_production_env(app_env: str) -> bool:
    return app_env.strip().lower() in {"production", "prod"}


def is_forbidden_dev_webhook_secret(secret: str) -> bool:
    normalized = secret.strip().lower()
    if normalized in {s.lower() for s in FORBIDDEN_DEV_WEBHOOK_SECRETS}:
        return True
    return has_forbidden_secret_prefix(normalized) or is_weak_secret(normalized)


def validate_webhook_signing_secret(secret: str, app_env: str) -> None:
    min_length = MIN_WEBHOOK_SECRET_LENGTH_PRODUCTION if _is_production_env(app_env) else 1
    validate_secret_strength(
        secret,
        field_name="WEBHOOK_SIGNING_SECRET",
        min_length=min_length,
        app_env=app_env,
    )
