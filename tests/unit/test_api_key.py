import pytest

from app.core.security.api_key import (
    is_api_key_valid,
    validate_api_key_config,
    verify_api_key_match,
)
from tests.support.secrets import TEST_API_KEY


def test_verify_api_key_match_timing_safe() -> None:
    assert verify_api_key_match(
        "pk_payflow_verify_match_key_32chars_v1", "pk_payflow_verify_match_key_32chars_v1"
    )
    assert not verify_api_key_match(
        "pk_payflow_verify_match_key_32chars_v1", "pk_payflow_verify_wrong_key_32chars"
    )


@pytest.mark.parametrize("forbidden", ["changeme", "test", "password", ""])
def test_forbidden_keys_rejected(forbidden: str) -> None:
    assert not is_api_key_valid(forbidden, app_env="test")


def test_short_key_rejected_in_test_env() -> None:
    assert not is_api_key_valid("short", app_env="test")


def test_placeholder_prefix_rejected() -> None:
    assert not is_api_key_valid("test-api-key-minimum-16", app_env="test")
    assert not is_api_key_valid("change-me-minimum-32-characters-long-key", app_env="production")


def test_weak_key_rejected() -> None:
    assert not is_api_key_valid("a" * 16, app_env="test")
    assert not is_api_key_valid("1234567890123456", app_env="test")


def test_valid_key_in_test_env() -> None:
    assert is_api_key_valid(TEST_API_KEY, app_env="test")


def test_production_requires_longer_key() -> None:
    assert not is_api_key_valid("12345678", app_env="production")
    assert not is_api_key_valid("pk_payflow_short_key_15chars_x", app_env="production")
    assert is_api_key_valid(TEST_API_KEY, app_env="production")


def test_validate_api_key_config_raises_for_changeme() -> None:
    with pytest.raises(ValueError, match="placeholder"):
        validate_api_key_config("changeme", "development")
