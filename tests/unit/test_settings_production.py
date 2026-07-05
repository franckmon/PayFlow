import pytest
from pydantic import ValidationError

from app.core.config.settings import Settings, get_settings
from tests.support.secrets import (
    PRODUCTION_API_KEY,
    PRODUCTION_OPS_API_KEY,
    PRODUCTION_PSP_API_KEY,
    PRODUCTION_REDIS_PASSWORD,
    PRODUCTION_WEBHOOK_SIGNING_SECRET,
    TEST_API_KEY,
    TEST_OPS_API_KEY,
)


def _production_env(**overrides: str) -> dict[str, str]:
    base = {
        "APP_NAME": "PayFlow",
        "APP_ENV": "production",
        "APP_VERSION": "0.1.0",
        "DEBUG": "false",
        "ENVIRONMENT": "docker",
        "DATABASE_URL": "postgresql+asyncpg://u:p@postgres:5432/payflow",
        "RABBITMQ_URL": "amqp://u:p@rabbitmq:5672/",
        "API_KEY": PRODUCTION_API_KEY,
        "OPS_API_KEY": PRODUCTION_OPS_API_KEY,
        "WEBHOOK_SIGNING_SECRET": PRODUCTION_WEBHOOK_SIGNING_SECRET,
    }
    base.update(overrides)
    return base


def _production_extensions_env(**overrides: str) -> dict[str, str]:
    base = _production_env(
        PORTFOLIO_EXTENSIONS_ENABLED="true",
        WEBHOOK_ALLOWED_DOMAINS="merchant.example.com",
        PSP_CHARGE_URL="https://psp.example.com/charge",
        PSP_API_KEY=PRODUCTION_PSP_API_KEY,
        OPS_ALLOWED_IPS="10.0.0.0/8,127.0.0.1",
        TRUSTED_PROXY_IPS="10.0.0.0/8",
        RATE_LIMIT_ENABLED="true",
        REDIS_URL=f"redis://:{PRODUCTION_REDIS_PASSWORD}@redis:6379/0",
    )
    base.update(overrides)
    return base


def test_production_settings_valid(monkeypatch: pytest.MonkeyPatch) -> None:
    for key, value in _production_env().items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    settings = Settings()
    assert settings.is_production
    assert settings.DEBUG is False


def test_production_rejects_debug_true(monkeypatch: pytest.MonkeyPatch) -> None:
    env = _production_env(DEBUG="true")
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    with pytest.raises(ValidationError, match="DEBUG must be false"):
        Settings()


def test_production_rejects_same_api_and_ops_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    shared_key = "pk_payflow_same_key_for_both_surfaces_32!"
    env = _production_env(
        API_KEY=shared_key,
        OPS_API_KEY=shared_key,
    )
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    with pytest.raises(ValidationError, match="must be different"):
        Settings()


def test_production_rejects_placeholder_webhook_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    env = _production_env(WEBHOOK_SIGNING_SECRET="dev-webhook-signing-secret-min-32-chars")
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    with pytest.raises(ValidationError, match="placeholder or development prefixes"):
        Settings()


def test_production_rejects_weak_webhook_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    env = _production_env(WEBHOOK_SIGNING_SECRET="a" * 32)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    with pytest.raises(ValidationError, match="too weak"):
        Settings()


def test_production_rejects_placeholder_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    env = _production_env(API_KEY="change-me-minimum-32-characters-long-key")
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    with pytest.raises(ValidationError, match="placeholder or development prefixes"):
        Settings()


def test_production_rejects_short_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    env = _production_env(API_KEY="pk_payflow_short_key_15chars_x")
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    with pytest.raises(ValidationError, match="at least 32 characters"):
        Settings()


def test_production_rejects_weak_redis_password(monkeypatch: pytest.MonkeyPatch) -> None:
    env = _production_extensions_env(REDIS_URL="redis://:123456789012345678901234@redis:6379/0")
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    with pytest.raises(ValidationError, match="too weak"):
        Settings()


def test_production_rejects_weak_psp_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    env = _production_extensions_env(PSP_API_KEY="a" * 32)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    with pytest.raises(ValidationError, match="too weak"):
        Settings()


def test_production_rejects_short_psp_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    env = _production_extensions_env(PSP_API_KEY="psp_short_key_15chars_x")
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    with pytest.raises(ValidationError, match="at least 32 characters"):
        Settings()


def test_production_skips_dotenv_file(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    dotenv = tmp_path / ".env"
    dotenv.write_text("DEBUG=true\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    for key, value in _production_env().items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    settings = Settings()
    assert settings.DEBUG is False


def test_production_rejects_missing_redis_url(monkeypatch: pytest.MonkeyPatch) -> None:
    env = _production_extensions_env(REDIS_URL="")
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    with pytest.raises(ValidationError, match="REDIS_URL is required"):
        Settings()


def test_production_rejects_redis_without_password(monkeypatch: pytest.MonkeyPatch) -> None:
    env = _production_extensions_env(REDIS_URL="redis://redis:6379/0")
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    with pytest.raises(ValidationError, match="authentication"):
        Settings()


def test_production_rejects_missing_trusted_proxy_ips(monkeypatch: pytest.MonkeyPatch) -> None:
    env = _production_extensions_env(TRUSTED_PROXY_IPS="")
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    with pytest.raises(ValidationError, match="TRUSTED_PROXY_IPS"):
        Settings()


def test_production_rejects_rate_limit_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    env = _production_extensions_env(RATE_LIMIT_ENABLED="false")
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    with pytest.raises(ValidationError, match="RATE_LIMIT_ENABLED"):
        Settings()


def test_webhook_signing_secret_required(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_NAME", "PayFlow")
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("APP_VERSION", "0.1.0")
    monkeypatch.setenv("DEBUG", "false")
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@localhost:5432/payflow")
    monkeypatch.setenv("RABBITMQ_URL", "amqp://guest:guest@localhost:5672/")
    monkeypatch.setenv("API_KEY", TEST_API_KEY)
    monkeypatch.setenv("OPS_API_KEY", TEST_OPS_API_KEY)
    monkeypatch.setenv("WEBHOOK_SIGNING_SECRET", "")
    get_settings.cache_clear()
    with pytest.raises(ValidationError, match="WEBHOOK_SIGNING_SECRET"):
        Settings()
