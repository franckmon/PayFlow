from __future__ import annotations

from urllib.parse import urlparse

ENVIRONMENT_LOCAL = "local"
ENVIRONMENT_DOCKER = "docker"

DOCKER_INTERNAL_SERVICE_HOSTS = frozenset({"rabbitmq", "postgres", "redis"})

_LOCAL_DEV_HOST_ERRORS: dict[str, str] = {
    "rabbitmq": (
        "Misconfigured local development: RABBITMQ_URL host is 'rabbitmq' "
        "(docker-compose service name) while ENVIRONMENT=local. "
        "Use 'cp .env.example .env' and keep localhost URLs for host-side workers. "
        "Do not run: export $(grep -v '^#' .env.example | xargs)."
    ),
    "postgres": (
        "Misconfigured local development: DATABASE_URL host is 'postgres' "
        "(docker-compose service name) while ENVIRONMENT=local. "
        "Use localhost in .env for host-side API and workers."
    ),
    "redis": (
        "Misconfigured local development: REDIS_URL host is 'redis' "
        "(docker-compose service name) while ENVIRONMENT=local. "
        "Use localhost in .env for host-side processes."
    ),
}


def normalize_environment(value: str) -> str:
    normalized = value.strip().lower()
    if normalized not in {ENVIRONMENT_LOCAL, ENVIRONMENT_DOCKER}:
        raise ValueError(
            f"ENVIRONMENT must be '{ENVIRONMENT_LOCAL}' or '{ENVIRONMENT_DOCKER}', got: {value!r}",
        )
    return normalized


def url_hostname(url: str) -> str:
    """Extract hostname from DATABASE_URL, RABBITMQ_URL, REDIS_URL, etc."""
    normalized = url.strip()
    if "://" in normalized:
        scheme, rest = normalized.split("://", 1)
        scheme_base = scheme.split("+", 1)[0]
        normalized = f"{scheme_base}://{rest}"
    return (urlparse(normalized).hostname or "").strip().lower()


def validate_runtime_environment(
    *,
    environment: str,
    database_url: str,
    rabbitmq_url: str,
    redis_url: str = "",
) -> None:
    """Reject docker-internal hostnames when running on the host (ENVIRONMENT=local)."""
    if normalize_environment(environment) != ENVIRONMENT_LOCAL:
        return

    host_checks = (
        (url_hostname(rabbitmq_url), "rabbitmq"),
        (url_hostname(database_url), "postgres"),
    )
    for resolved_host, internal_host in host_checks:
        if resolved_host in DOCKER_INTERNAL_SERVICE_HOSTS and resolved_host == internal_host:
            raise ValueError(_LOCAL_DEV_HOST_ERRORS[internal_host])

    if redis_url.strip():
        redis_host = url_hostname(redis_url)
        if redis_host in DOCKER_INTERNAL_SERVICE_HOSTS and redis_host == "redis":
            raise ValueError(_LOCAL_DEV_HOST_ERRORS["redis"])
