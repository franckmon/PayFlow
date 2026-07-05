import pytest

from app.core.security.secrets import (
    is_forbidden_dev_webhook_secret,
    validate_webhook_signing_secret,
)
from tests.support.secrets import TEST_WEBHOOK_SIGNING_SECRET


@pytest.mark.parametrize(
    "secret",
    [
        "dev-webhook-signing-secret-min-32-chars",
        "test-webhook-signing-secret-min-32-chars",
        "changeme-webhook-signing-secret-min-32-chars",
    ],
)
def test_forbidden_dev_webhook_secrets(secret: str) -> None:
    assert is_forbidden_dev_webhook_secret(secret) is True


def test_valid_webhook_secret_not_forbidden() -> None:
    assert is_forbidden_dev_webhook_secret(TEST_WEBHOOK_SIGNING_SECRET) is False


def test_validate_webhook_signing_secret_accepts_test_key() -> None:
    validate_webhook_signing_secret(TEST_WEBHOOK_SIGNING_SECRET, "test")


def test_validate_webhook_signing_secret_rejects_empty() -> None:
    with pytest.raises(ValueError, match="WEBHOOK_SIGNING_SECRET"):
        validate_webhook_signing_secret("", "test")
