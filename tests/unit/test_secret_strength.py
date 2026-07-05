import pytest

from app.core.security.secret_strength import (
    has_forbidden_secret_prefix,
    is_all_same_character,
    is_simple_ascii_sequence,
    is_weak_literal_secret,
    is_weak_secret,
    validate_secret_strength,
)
from tests.support.secrets import (
    PRODUCTION_API_KEY,
    PRODUCTION_REDIS_PASSWORD,
    PRODUCTION_WEBHOOK_SIGNING_SECRET,
)


@pytest.mark.parametrize(
    "value",
    [
        "change-me-minimum-32-characters-long-key",
        "changeme-production-key-32-characters",
        "test-api-key-minimum-16",
        "testing-api-key-minimum-32-characters",
        "example-api-key-minimum-32-characters",
        "sample-api-key-minimum-32-characters",
        "dummy-api-key-minimum-32-characters",
        "dev-api-key-minimum-32-characters",
        "local-api-key-minimum-32-characters",
        "ci-api-key-minimum-32-characters",
    ],
)
def test_forbidden_prefixes_case_insensitive(value: str) -> None:
    assert has_forbidden_secret_prefix(value)
    assert has_forbidden_secret_prefix(value.upper())


def test_all_same_character_detected() -> None:
    assert is_all_same_character("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")
    assert not is_all_same_character(PRODUCTION_API_KEY)


def test_simple_sequence_detected() -> None:
    assert is_simple_ascii_sequence("1234567890")
    assert is_simple_ascii_sequence("abcdefgh")
    assert not is_simple_ascii_sequence(PRODUCTION_API_KEY)


def test_weak_literals_detected() -> None:
    assert is_weak_literal_secret("password123456789012345678901234")
    assert is_weak_literal_secret("secret123456789012345678901234")
    assert not is_weak_literal_secret(PRODUCTION_WEBHOOK_SIGNING_SECRET)


def test_is_weak_secret_combines_checks() -> None:
    assert is_weak_secret("a" * 32)
    assert is_weak_secret("12345678901234567890123456789012")
    assert not is_weak_secret(PRODUCTION_REDIS_PASSWORD)


def test_validate_secret_strength_accepts_strong_value() -> None:
    validate_secret_strength(
        PRODUCTION_API_KEY,
        field_name="API_KEY",
        min_length=32,
        app_env="production",
    )


def test_validate_secret_strength_rejects_short_value() -> None:
    with pytest.raises(ValueError, match="at least 32 characters"):
        validate_secret_strength(
            "pk_payflow_short_key_15chars_x",
            field_name="API_KEY",
            min_length=32,
            app_env="production",
        )


def test_validate_secret_strength_rejects_placeholder() -> None:
    with pytest.raises(ValueError, match="placeholder or development prefixes"):
        validate_secret_strength(
            "change-me-minimum-32-characters-long-key",
            field_name="API_KEY",
            min_length=32,
            app_env="production",
        )


def test_validate_secret_strength_rejects_weak_value() -> None:
    with pytest.raises(ValueError, match="too weak"):
        validate_secret_strength(
            "a" * 32,
            field_name="WEBHOOK_SIGNING_SECRET",
            min_length=32,
            app_env="production",
        )
