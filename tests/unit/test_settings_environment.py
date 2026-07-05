import pytest
from pydantic import ValidationError

from app.core.config.settings import Settings, get_settings
from tests.support.secrets import TEST_API_KEY, TEST_OPS_API_KEY, TEST_WEBHOOK_SIGNING_SECRET


def _local_env(**overrides: str) -> dict[str, str]:
    base = {
        "APP_NAME": "PayFlow",
        "APP_ENV": "development",
        "APP_VERSION": "0.1.0",
        "DEBUG": "true",
        "ENVIRONMENT": "local",
        "DATABASE_URL": "postgresql+asyncpg://u:p@localhost:5432/payflow",
        "RABBITMQ_URL": "amqp://u:p@localhost:5672/",
        "API_KEY": TEST_API_KEY,
        "OPS_API_KEY": TEST_OPS_API_KEY,
        "WEBHOOK_SIGNING_SECRET": TEST_WEBHOOK_SIGNING_SECRET,
    }
    base.update(overrides)
    return base


def test_local_environment_accepts_localhost_urls(monkeypatch: pytest.MonkeyPatch) -> None:
    for key, value in _local_env().items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    settings = Settings()
    assert settings.ENVIRONMENT == "local"
    assert settings.rabbitmq_host == "localhost"
    assert settings.database_host == "localhost"


def test_local_environment_rejects_docker_rabbitmq_host(monkeypatch: pytest.MonkeyPatch) -> None:
    env = _local_env(RABBITMQ_URL="amqp://u:p@rabbitmq:5672/")
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    with pytest.raises(ValidationError, match="RABBITMQ_URL host is 'rabbitmq'"):
        Settings()


def test_local_environment_rejects_docker_postgres_host(monkeypatch: pytest.MonkeyPatch) -> None:
    env = _local_env(DATABASE_URL="postgresql+asyncpg://u:p@postgres:5432/payflow")
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    with pytest.raises(ValidationError, match="DATABASE_URL host is 'postgres'"):
        Settings()


def test_docker_environment_accepts_service_hostnames(monkeypatch: pytest.MonkeyPatch) -> None:
    env = _local_env(
        ENVIRONMENT="docker",
        DATABASE_URL="postgresql+asyncpg://u:p@postgres:5432/payflow",
        RABBITMQ_URL="amqp://u:p@rabbitmq:5672/",
    )
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    settings = Settings()
    assert settings.rabbitmq_host == "rabbitmq"
    assert settings.database_host == "postgres"


def test_invalid_environment_value_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    env = _local_env(ENVIRONMENT="staging")
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    with pytest.raises(ValidationError, match="ENVIRONMENT must be"):
        Settings()
