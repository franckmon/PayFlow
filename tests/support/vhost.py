from __future__ import annotations

import os
import urllib.parse
from urllib.parse import urlparse

import httpx

TEST_RABBITMQ_VHOST = "payflow_test"
DEFAULT_TEST_RABBITMQ_USER = "guest"
DEFAULT_TEST_RABBITMQ_PASSWORD = "guest"


def test_rabbitmq_vhost() -> str:
    return os.environ.get("TEST_RABBITMQ_VHOST", TEST_RABBITMQ_VHOST).strip() or TEST_RABBITMQ_VHOST


def _management_credentials(
    *,
    user: str | None = None,
    password: str | None = None,
) -> tuple[str, str]:
    if user is not None and password is not None:
        return user, password

    url = os.environ.get("RABBITMQ_URL", "").strip()
    if url:
        parsed = urlparse(url)
        resolved_user = parsed.username or os.environ.get(
            "RABBITMQ_USER", DEFAULT_TEST_RABBITMQ_USER
        )
        resolved_password = parsed.password or os.environ.get(
            "RABBITMQ_PASSWORD",
            DEFAULT_TEST_RABBITMQ_PASSWORD,
        )
        if resolved_user:
            resolved_user = urllib.parse.unquote(resolved_user)
        if resolved_password:
            resolved_password = urllib.parse.unquote(resolved_password)
        return (
            resolved_user or DEFAULT_TEST_RABBITMQ_USER,
            resolved_password or DEFAULT_TEST_RABBITMQ_PASSWORD,
        )

    return (
        os.environ.get("TEST_RABBITMQ_USER", DEFAULT_TEST_RABBITMQ_USER),
        os.environ.get("TEST_RABBITMQ_PASSWORD", DEFAULT_TEST_RABBITMQ_PASSWORD),
    )


def build_test_broker_url(
    *,
    host: str = "localhost",
    port: int = 5672,
    user: str | None = None,
    password: str | None = None,
    vhost: str | None = None,
) -> str:
    resolved_user, resolved_password = _management_credentials(user=user, password=password)
    vhost_path = vhost or test_rabbitmq_vhost()
    encoded_vhost = urllib.parse.quote(vhost_path, safe="")
    return f"amqp://{resolved_user}:{resolved_password}@{host}:{port}/{encoded_vhost}"


def ensure_test_vhost_exists(
    *,
    user: str | None = None,
    password: str | None = None,
) -> None:
    """Create dedicated test vhost and grant permissions via management API."""
    vhost = test_rabbitmq_vhost()
    resolved_user, resolved_password = _management_credentials(user=user, password=password)
    management_port = int(os.environ.get("RABBITMQ_MANAGEMENT_PORT", "15672"))
    base = f"http://{resolved_user}:{resolved_password}@localhost:{management_port}/api"
    encoded_vhost = urllib.parse.quote(vhost, safe="")

    try:
        with httpx.Client(timeout=2.0) as client:
            response = client.put(f"{base}/vhosts/{encoded_vhost}")
            if response.status_code not in {201, 204}:
                return
            perm = client.put(
                f"{base}/permissions/{encoded_vhost}/{urllib.parse.quote(resolved_user, safe='')}",
                json={"configure": ".*", "write": ".*", "read": ".*"},
            )
            if perm.status_code not in {201, 204}:
                return
    except httpx.HTTPError:
        return
