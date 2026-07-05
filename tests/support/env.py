from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlparse

from tests.support.secrets import TEST_API_KEY, TEST_OPS_API_KEY, TEST_WEBHOOK_SIGNING_SECRET

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def load_dotenv_for_tests() -> None:
    """Load `.env` without overriding explicit shell/CI variables."""
    env_path = PROJECT_ROOT / ".env"
    if not env_path.is_file():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip())


def configure_test_environment() -> None:
    """Apply baseline env vars shared by unit and integration tests."""
    load_dotenv_for_tests()

    if not os.environ.get("TEST_RABBITMQ_URL"):
        shell_rabbitmq_url = os.environ.get("RABBITMQ_URL", "")
        if urlparse(shell_rabbitmq_url).hostname in {"rabbitmq", "postgres"}:
            os.environ.pop("RABBITMQ_URL", None)
            load_dotenv_for_tests()

    os.environ.setdefault("APP_NAME", "PayFlow")
    os.environ.setdefault("APP_ENV", "test")
    os.environ.setdefault("APP_VERSION", "0.1.0")
    os.environ.setdefault("DEBUG", "false")
    os.environ.setdefault("API_KEY", TEST_API_KEY)
    os.environ.setdefault("OPS_API_KEY", TEST_OPS_API_KEY)
    os.environ.setdefault("WEBHOOK_SIGNING_SECRET", TEST_WEBHOOK_SIGNING_SECRET)
    os.environ.setdefault("ENVIRONMENT", "local")
    os.environ.setdefault("WEBHOOK_OUTBOX_ENABLED", "false")
    os.environ.setdefault("RATE_LIMIT_ENABLED", "false")
    os.environ.setdefault("QUEUE_HARDENING_ENABLED", "false")
    os.environ.setdefault("TEST_RABBITMQ_USER", "guest")
    os.environ.setdefault("TEST_RABBITMQ_PASSWORD", "guest")
    os.environ.setdefault(
        "DATABASE_URL",
        "postgresql+asyncpg://payflow:payflow@127.0.0.1:5432/payflow_test",
    )
    os.environ.setdefault("RABBITMQ_URL", "amqp://guest:guest@127.0.0.1:5672/")
