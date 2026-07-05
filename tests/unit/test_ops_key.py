import pytest

from app.core.security.ops_key import validate_ops_key_config, verify_ops_key_match
from tests.support.secrets import TEST_OPS_API_KEY


def test_validate_ops_key_config_accepts_strong_key() -> None:
    validate_ops_key_config(TEST_OPS_API_KEY, app_env="test")


def test_validate_ops_key_config_rejects_weak_key() -> None:
    with pytest.raises(ValueError, match="OPS_API_KEY"):
        validate_ops_key_config("short", app_env="test")


def test_verify_ops_key_match() -> None:
    assert verify_ops_key_match(TEST_OPS_API_KEY, TEST_OPS_API_KEY) is True
    assert verify_ops_key_match("wrong", TEST_OPS_API_KEY) is False
