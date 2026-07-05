import pytest

from tests.support.broker import (
    broker_credentials_from_env,
    broker_tcp_reachable,
    default_test_rabbitmq_url,
    resolve_rabbitmq_url,
)
from tests.support.broker import (
    test_broker_credentials_from_env as get_test_broker_credentials,
)


def test_resolve_rabbitmq_url_prefers_test_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_RABBITMQ_URL", "amqp://guest:guest@localhost:5672/ci")
    assert resolve_rabbitmq_url() == "amqp://guest:guest@localhost:5672/ci"


def test_resolve_rabbitmq_url_never_uses_docker_internal_hostname(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("TEST_RABBITMQ_URL", raising=False)
    monkeypatch.setenv("RABBITMQ_URL", "amqp://guest:guest@rabbitmq:5672/")
    monkeypatch.setattr("tests.support.broker._resolve_working_test_url", lambda **kwargs: None)

    def fail_testcontainers() -> str:
        raise RuntimeError("testcontainers unavailable")

    monkeypatch.setattr(
        "tests.support.broker._start_rabbitmq_testcontainer",
        fail_testcontainers,
    )

    url = resolve_rabbitmq_url()
    assert "rabbitmq" not in url
    assert url == default_test_rabbitmq_url()


def test_broker_credentials_from_env_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RABBITMQ_URL", "amqp://change-me:change-me@localhost:5672/")
    user, password, host, port = broker_credentials_from_env()
    assert user == "change-me"
    assert password == "change-me"
    assert host == "localhost"
    assert port == 5672


def test_test_broker_credentials_default_to_guest() -> None:
    user, password = get_test_broker_credentials()
    assert user == "guest"
    assert password == "guest"


def test_broker_tcp_reachable_localhost() -> None:
    test_url = default_test_rabbitmq_url()
    if not broker_tcp_reachable(test_url, timeout=0.5):
        pytest.skip("RabbitMQ not running on localhost:5672")

    assert broker_tcp_reachable(test_url)
