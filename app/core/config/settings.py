import os
from functools import lru_cache

from pydantic import model_validator
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict

from app.core.config.environment import (
    ENVIRONMENT_LOCAL,
    url_hostname,
    validate_runtime_environment,
)
from app.core.security.api_key import validate_api_key_config
from app.core.security.client_ip import parse_ip_allowlist
from app.core.security.ops_key import validate_ops_key_config
from app.core.security.redis_url import redis_url_has_password, validate_redis_password
from app.core.security.secret_strength import (
    MIN_API_KEY_LENGTH_PRODUCTION,
    validate_secret_strength,
)
from app.core.security.secrets import validate_webhook_signing_secret

_PRODUCTION_ENVS = frozenset({"production", "prod"})


def _is_production_env(app_env: str) -> bool:
    return app_env.strip().lower() in _PRODUCTION_ENVS


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    APP_NAME: str
    APP_ENV: str
    APP_VERSION: str = "0.1.0"
    DEBUG: bool = False

    # Host-side local dev vs docker-compose network.
    ENVIRONMENT: str = ENVIRONMENT_LOCAL

    # Test-assignment mode: core flow only.
    PORTFOLIO_EXTENSIONS_ENABLED: bool = False
    WEBHOOK_OUTBOX_ENABLED: bool = False

    DATABASE_URL: str
    RABBITMQ_URL: str
    REDIS_URL: str = ""

    API_KEY: str
    OPS_API_KEY: str

    OUTBOX_POLL_INTERVAL_SECONDS: float = 2.0
    OUTBOX_BATCH_SIZE: int = 20
    HEARTBEAT_INTERVAL_SECONDS: float = 30.0
    STALE_PROCESSING_SECONDS: float = 120.0
    WEBHOOK_TIMEOUT_SECONDS: float = 5.0
    CONSUMER_PREFETCH_COUNT: int = 1
    WEBHOOK_OUTBOX_POLL_INTERVAL_SECONDS: float = 2.0
    FAILED_RECOVERY_COOLDOWN_SECONDS: float = 300.0
    WEBHOOK_ALLOWED_DOMAINS: str = ""
    WEBHOOK_SIGNING_SECRET: str

    PSP_CHARGE_URL: str = ""
    PSP_API_KEY: str = ""
    PSP_TIMEOUT_SECONDS: float = 30.0

    RECONCILIATION_POLL_INTERVAL_SECONDS: float = 30.0
    RECONCILIATION_STALE_PENDING_SECONDS: float = 300.0
    RECONCILIATION_BATCH_SIZE: int = 20
    RECONCILIATION_MAX_RETRY_ATTEMPTS: int = 10

    RATE_LIMIT_ENABLED: bool = False

    TRUSTED_PROXY_IPS: str = ""
    OPS_ALLOWED_IPS: str = ""
    OPS_MTLS_HEADER: str = ""
    OPS_MTLS_HEADER_VALUE: str = "true"
    OPS_ACTION_COOLDOWN_SECONDS: float = 60.0

    QUEUE_MAX_LENGTH: int = 100_000
    DLQ_MESSAGE_TTL_MS: int = 7 * 24 * 60 * 60 * 1000
    QUEUE_HARDENING_ENABLED: bool = True
    WEBHOOK_RATE_LIMIT_PER_MERCHANT: int = 100
    WEBHOOK_RATE_LIMIT_WINDOW_SECONDS: float = 60.0

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        app_env = os.environ.get("APP_ENV", "").strip().lower()
        if app_env in _PRODUCTION_ENVS:
            return init_settings, env_settings, file_secret_settings
        return init_settings, env_settings, dotenv_settings, file_secret_settings

    @model_validator(mode="after")
    def validate_security(self) -> "Settings":
        validate_api_key_config(self.API_KEY, self.APP_ENV)
        validate_ops_key_config(self.OPS_API_KEY, self.APP_ENV)

        validate_webhook_signing_secret(self.WEBHOOK_SIGNING_SECRET, self.APP_ENV)

        if _is_production_env(self.APP_ENV):
            if self.DEBUG:
                raise ValueError("DEBUG must be false in production")
            if self.API_KEY == self.OPS_API_KEY:
                raise ValueError("API_KEY and OPS_API_KEY must be different in production")

        if _is_production_env(self.APP_ENV) and self.portfolio_extensions_enabled:
            if not self.PSP_CHARGE_URL.strip():
                raise ValueError("PSP_CHARGE_URL is required in production")
            if not self.PSP_API_KEY.strip():
                raise ValueError("PSP_API_KEY is required in production")
            validate_secret_strength(
                self.PSP_API_KEY,
                field_name="PSP_API_KEY",
                min_length=MIN_API_KEY_LENGTH_PRODUCTION,
                app_env=self.APP_ENV,
            )
            if not self.WEBHOOK_ALLOWED_DOMAINS.strip():
                raise ValueError(
                    "WEBHOOK_ALLOWED_DOMAINS is required in production",
                )
            if not self.OPS_ALLOWED_IPS.strip() and not self.OPS_MTLS_HEADER.strip():
                raise ValueError(
                    "OPS_ALLOWED_IPS or OPS_MTLS_HEADER is required in production",
                )
            if not self.REDIS_URL.strip():
                raise ValueError("REDIS_URL is required in production")
            if not redis_url_has_password(self.REDIS_URL):
                raise ValueError("REDIS_URL must include authentication in production")
            validate_redis_password(self.REDIS_URL, app_env=self.APP_ENV)
            if not self.TRUSTED_PROXY_IPS.strip():
                raise ValueError("TRUSTED_PROXY_IPS is required in production")
            if not self.RATE_LIMIT_ENABLED:
                raise ValueError("RATE_LIMIT_ENABLED must be true in production")

        validate_runtime_environment(
            environment=self.ENVIRONMENT,
            database_url=self.DATABASE_URL,
            rabbitmq_url=self.RABBITMQ_URL,
            redis_url=self.REDIS_URL,
        )

        return self

    @property
    def rabbitmq_host(self) -> str:
        return url_hostname(self.RABBITMQ_URL)

    @property
    def database_host(self) -> str:
        return url_hostname(self.DATABASE_URL)

    @property
    def is_production(self) -> bool:
        return _is_production_env(self.APP_ENV)

    @property
    def portfolio_extensions_enabled(self) -> bool:
        return self.PORTFOLIO_EXTENSIONS_ENABLED

    @property
    def webhook_outbox_enabled(self) -> bool:
        return self.PORTFOLIO_EXTENSIONS_ENABLED and self.WEBHOOK_OUTBOX_ENABLED

    @property
    def ops_allowed_networks(self) -> tuple:
        return parse_ip_allowlist(self.OPS_ALLOWED_IPS)


@lru_cache
def get_settings() -> Settings:
    return Settings()
