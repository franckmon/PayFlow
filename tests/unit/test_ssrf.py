import ipaddress

import pytest

from app.core.security.ssrf import UnsafeWebhookUrlError, validate_webhook_url


def test_public_https_url_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "app.core.security.ssrf._resolve_host_ips",
        lambda _host: [ipaddress.ip_address("93.184.216.34")],
    )
    assert validate_webhook_url("https://example.com/webhook") == "https://example.com/webhook"


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/hook",
        "http://localhost/hook",
        "http://10.0.0.1/hook",
        "http://192.168.1.1/hook",
        "http://169.254.169.254/latest/meta-data",
        "ftp://example.com/hook",
    ],
)
def test_blocked_urls(url: str) -> None:
    with pytest.raises(UnsafeWebhookUrlError):
        validate_webhook_url(url)


def test_allowlist_enforced() -> None:
    with pytest.raises(UnsafeWebhookUrlError):
        validate_webhook_url(
            "https://evil.com/hook",
            allowed_domains=frozenset({"example.com"}),
        )

    assert validate_webhook_url(
        "https://pay.example.com/hook",
        allowed_domains=frozenset({"example.com"}),
    )


def test_allowlist_still_blocks_private_ip_resolution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.core.security.ssrf._resolve_host_ips",
        lambda _host: [ipaddress.ip_address("10.0.0.50")],
    )
    with pytest.raises(UnsafeWebhookUrlError, match="private or local"):
        validate_webhook_url(
            "https://merchant.example.com/webhook",
            allowed_domains=frozenset({"example.com"}),
        )


def test_allowlist_still_blocks_literal_private_ip() -> None:
    with pytest.raises(UnsafeWebhookUrlError, match="private or local"):
        validate_webhook_url(
            "https://10.0.0.1/webhook",
            allowed_domains=frozenset({"10.0.0.1"}),
        )


def test_require_https_in_production_mode() -> None:
    with pytest.raises(UnsafeWebhookUrlError, match="https"):
        validate_webhook_url("http://example.com/hook", require_https=True)


def test_missing_hostname_rejected() -> None:
    with pytest.raises(UnsafeWebhookUrlError, match="hostname"):
        validate_webhook_url("https:///hook")


def test_dns_resolution_failure_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    import socket

    def _fail(*_args: object, **_kwargs: object) -> list[tuple]:
        raise socket.gaierror("lookup failed")

    monkeypatch.setattr("app.core.security.ssrf.socket.getaddrinfo", _fail)
    with pytest.raises(UnsafeWebhookUrlError, match="cannot resolve"):
        validate_webhook_url("https://missing.example/hook")


def test_internal_tld_blocked() -> None:
    with pytest.raises(UnsafeWebhookUrlError, match="not allowed"):
        validate_webhook_url("https://service.internal/hook")


def test_blocked_metadata_hostname() -> None:
    with pytest.raises(UnsafeWebhookUrlError, match="not allowed"):
        validate_webhook_url("https://metadata.google.internal/hook")
