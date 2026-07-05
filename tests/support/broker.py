from __future__ import annotations

import os
import socket
import urllib.parse
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urlunparse

import httpx

from tests.support.vhost import (
    DEFAULT_TEST_RABBITMQ_PASSWORD,
    DEFAULT_TEST_RABBITMQ_USER,
    build_test_broker_url,
    ensure_test_vhost_exists,
)

DOCKER_INTERNAL_HOSTS = frozenset({"rabbitmq", "postgres"})

_rabbitmq_container: Any = None
PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _unquote(value: str | None, *, default: str) -> str:
    if not value:
        return default
    return urllib.parse.unquote(value)


def test_broker_credentials_from_env() -> tuple[str, str]:
    """Credentials for host-side pytest."""
    explicit = os.environ.get("TEST_RABBITMQ_URL", "").strip()
    if explicit:
        parsed = urlparse(explicit)
        return (
            _unquote(parsed.username, default=DEFAULT_TEST_RABBITMQ_USER),
            _unquote(parsed.password, default=DEFAULT_TEST_RABBITMQ_PASSWORD),
        )

    return (
        os.environ.get("TEST_RABBITMQ_USER", DEFAULT_TEST_RABBITMQ_USER),
        os.environ.get("TEST_RABBITMQ_PASSWORD", DEFAULT_TEST_RABBITMQ_PASSWORD),
    )


def broker_credentials_from_env() -> tuple[str, str, str, int]:
    """Resolve broker credentials/host from ``RABBITMQ_URL`` or env vars."""
    url = os.environ.get("RABBITMQ_URL", "").strip()
    if url:
        rewritten = rewrite_docker_internal_host(url)
        parsed = urlparse(rewritten)
        host = parsed.hostname or "localhost"
        port = parsed.port or 5672
        user = _unquote(parsed.username, default=os.environ.get("RABBITMQ_USER", "guest"))
        password = _unquote(parsed.password, default=os.environ.get("RABBITMQ_PASSWORD", "guest"))
        return user, password, host, port

    user = os.environ.get("RABBITMQ_USER", "guest")
    password = os.environ.get("RABBITMQ_PASSWORD", "guest")
    port = int(os.environ.get("RABBITMQ_PORT", "5672"))
    return user, password, "localhost", port


def _dotenv_rabbitmq_credentials() -> tuple[str, str] | None:
    """Read broker credentials from project ``.env``."""
    env_path = PROJECT_ROOT / ".env"
    if not env_path.is_file():
        return None

    values: dict[str, str] = {}
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip()

    url = values.get("RABBITMQ_URL", "").strip()
    if url:
        parsed = urlparse(url)
        user = _unquote(parsed.username, default=values.get("RABBITMQ_USER", "guest"))
        password = _unquote(parsed.password, default=values.get("RABBITMQ_PASSWORD", "guest"))
        return user, password

    user = values.get("RABBITMQ_USER")
    password = values.get("RABBITMQ_PASSWORD")
    if user and password:
        return user, password
    return None


def _credential_candidates() -> list[tuple[str, str]]:
    """Ordered broker credential pairs to try during pytest URL resolution."""
    seen: set[tuple[str, str]] = set()
    candidates: list[tuple[str, str]] = []

    def add(user: str | None, password: str | None) -> None:
        resolved = (user or DEFAULT_TEST_RABBITMQ_USER, password or DEFAULT_TEST_RABBITMQ_PASSWORD)
        if resolved not in seen:
            seen.add(resolved)
            candidates.append(resolved)

    test_user, test_password = test_broker_credentials_from_env()
    add(test_user, test_password)
    add(DEFAULT_TEST_RABBITMQ_USER, DEFAULT_TEST_RABBITMQ_PASSWORD)

    dotenv_creds = _dotenv_rabbitmq_credentials()
    if dotenv_creds is not None:
        add(*dotenv_creds)

    env_url = os.environ.get("RABBITMQ_URL", "").strip()
    if env_url and urlparse(env_url).hostname not in DOCKER_INTERNAL_HOSTS:
        env_user, env_password, _, _ = broker_credentials_from_env()
        add(env_user, env_password)

    return candidates


def default_test_rabbitmq_url(*, user: str | None = None, password: str | None = None) -> str:
    resolved_user, resolved_password = test_broker_credentials_from_env()
    return build_test_broker_url(
        user=user or resolved_user,
        password=password or resolved_password,
    )


def _tcp_reachable(host: str, port: int, *, timeout: float = 2.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _rabbitmq_management_auth_ok(
    user: str,
    password: str,
    *,
    host: str = "localhost",
    management_port: int | None = None,
) -> bool:
    port = management_port or int(os.environ.get("RABBITMQ_MANAGEMENT_PORT", "15672"))
    try:
        with httpx.Client(timeout=2.0) as client:
            response = client.get(f"http://{user}:{password}@{host}:{port}/api/whoami")
            return response.status_code == 200
    except httpx.HTTPError:
        return False


def rewrite_docker_internal_host(url: str, *, local_host: str = "localhost") -> str:
    """Replace docker-compose service hostnames with localhost for host-side tests."""
    parsed = urlparse(url)
    if parsed.hostname not in DOCKER_INTERNAL_HOSTS:
        return url
    port = parsed.port
    if parsed.hostname == "postgres" and port is None:
        port = 5432
    if parsed.hostname == "rabbitmq" and port is None:
        port = 5672
    netloc = parsed.netloc
    if "@" in netloc:
        creds, _hostport = netloc.rsplit("@", 1)
        hostport = f"{local_host}:{port}" if port else local_host
        netloc = f"{creds}@{hostport}"
    else:
        netloc = f"{local_host}:{port}" if port else local_host
    return urlunparse(parsed._replace(netloc=netloc))


def broker_tcp_reachable(url: str, *, timeout: float = 2.0) -> bool:
    parsed = urlparse(url)
    host = parsed.hostname
    if not host:
        return False
    port = parsed.port or 5672
    return _tcp_reachable(host, port, timeout=timeout)


def _resolve_working_test_url(*, host: str = "localhost", port: int = 5672) -> str | None:
    if not _tcp_reachable(host, port):
        return None

    for user, password in _credential_candidates():
        if _rabbitmq_management_auth_ok(user, password, host=host):
            ensure_test_vhost_exists(user=user, password=password)
            return build_test_broker_url(user=user, password=password, host=host, port=port)

    return None


def _start_rabbitmq_testcontainer() -> str:
    """Start ephemeral RabbitMQ via testcontainers."""
    from testcontainers.rabbitmq import RabbitMqContainer

    global _rabbitmq_container
    _rabbitmq_container = RabbitMqContainer("rabbitmq:3-management")
    _rabbitmq_container.start()
    return _rabbitmq_container.get_connection_url()


def resolve_rabbitmq_url() -> str:
    """Resolve broker URL for pytest."""
    global _rabbitmq_container

    explicit = os.environ.get("TEST_RABBITMQ_URL", "").strip()
    if explicit:
        url = rewrite_docker_internal_host(explicit)
        parsed = urlparse(url)
        user = _unquote(parsed.username, default=DEFAULT_TEST_RABBITMQ_USER)
        password = _unquote(parsed.password, default=DEFAULT_TEST_RABBITMQ_PASSWORD)
        ensure_test_vhost_exists(user=user, password=password)
        return url

    env_user, env_password, env_host, env_port = broker_credentials_from_env()
    host = env_host if env_host not in DOCKER_INTERNAL_HOSTS else "localhost"
    port = env_port

    working = _resolve_working_test_url(host=host, port=port)
    if working is not None:
        return working

    try:
        container_url = _start_rabbitmq_testcontainer()
        parsed = urlparse(container_url)
        user = _unquote(parsed.username, default=DEFAULT_TEST_RABBITMQ_USER)
        password = _unquote(parsed.password, default=DEFAULT_TEST_RABBITMQ_PASSWORD)
        ensure_test_vhost_exists(user=user, password=password)
        return build_test_broker_url(
            user=user,
            password=password,
            host=parsed.hostname or "localhost",
            port=parsed.port or 5672,
        )
    except Exception:
        return default_test_rabbitmq_url()


def stop_rabbitmq_container() -> None:
    global _rabbitmq_container
    if _rabbitmq_container is not None:
        _rabbitmq_container.stop()
        _rabbitmq_container = None
