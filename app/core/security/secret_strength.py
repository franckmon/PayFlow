from __future__ import annotations

from typing import Final

FORBIDDEN_SECRET_PREFIXES: Final[tuple[str, ...]] = (
    "change-me",
    "changeme",
    "test-",
    "testing-",
    "example",
    "sample",
    "dummy",
    "dev-",
    "local-",
    "ci-",
)

WEAK_LITERAL_SECRETS: Final[frozenset[str]] = frozenset(
    {
        "",
        "changeme",
        "change-me",
        "test",
        "api_key",
        "password",
        "secret",
        "123456",
    },
)

MIN_API_KEY_LENGTH_PRODUCTION: Final[int] = 32
MIN_WEBHOOK_SECRET_LENGTH_PRODUCTION: Final[int] = 32
MIN_REDIS_PASSWORD_LENGTH_PRODUCTION: Final[int] = 24


def has_forbidden_secret_prefix(value: str) -> bool:
    normalized = value.strip().lower()
    return any(normalized.startswith(prefix) for prefix in FORBIDDEN_SECRET_PREFIXES)


def is_all_same_character(value: str) -> bool:
    normalized = value.strip()
    return len(normalized) >= 2 and len(set(normalized)) == 1


def is_simple_ascii_sequence(value: str) -> bool:
    normalized = value.strip()
    if len(normalized) < 6:
        return False
    if normalized.isdigit():
        return all(
            int(normalized[index + 1]) == (int(normalized[index]) + 1) % 10
            for index in range(len(normalized) - 1)
        )
    if normalized.isalpha() and normalized.islower():
        return all(
            ord(normalized[index + 1]) - ord(normalized[index]) == 1
            for index in range(len(normalized) - 1)
        )
    return all(
        ord(normalized[index + 1]) - ord(normalized[index]) == 1
        for index in range(len(normalized) - 1)
    )


def is_weak_literal_secret(value: str) -> bool:
    normalized = value.strip()
    lower = normalized.lower()
    if lower in WEAK_LITERAL_SECRETS:
        return True
    return lower.startswith("password") or lower.startswith("secret")


def is_weak_secret(value: str) -> bool:
    if is_all_same_character(value):
        return True
    if is_simple_ascii_sequence(value):
        return True
    return is_weak_literal_secret(value)


def validate_secret_strength(
    value: str,
    *,
    field_name: str,
    min_length: int,
    app_env: str,
) -> None:
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{field_name} is required")

    if has_forbidden_secret_prefix(normalized):
        raise ValueError(
            f"{field_name} must not use placeholder or development prefixes "
            f"({', '.join(FORBIDDEN_SECRET_PREFIXES)})",
        )

    if len(normalized) < min_length:
        raise ValueError(
            f"{field_name} must be at least {min_length} characters in {app_env}",
        )

    if is_weak_secret(normalized):
        raise ValueError(
            f"{field_name} is too weak: use a high-entropy random value "
            "(avoid repeated characters, simple sequences, and common literals)",
        )
