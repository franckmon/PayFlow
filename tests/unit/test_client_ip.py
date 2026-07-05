import ipaddress

from starlette.requests import Request

from app.core.security.client_ip import (
    extract_client_ip,
    is_ip_allowed,
    parse_ip_allowlist,
    parse_trusted_proxy_networks,
)


def test_parse_ip_allowlist_cidr_without_expansion() -> None:
    networks, hosts = parse_ip_allowlist("10.0.0.0/8,192.168.1.5")
    assert len(networks) == 1
    assert ipaddress.ip_network("10.0.0.0/8") in networks
    assert ipaddress.ip_address("192.168.1.5") in hosts
    assert len(hosts) == 1


def test_is_ip_allowed_cidr_membership() -> None:
    networks, hosts = parse_ip_allowlist("10.0.0.0/8,127.0.0.1")
    assert is_ip_allowed("10.42.1.99", networks=networks, hosts=hosts)
    assert is_ip_allowed("127.0.0.1", networks=networks, hosts=hosts)
    assert not is_ip_allowed("8.8.8.8", networks=networks, hosts=hosts)


def test_is_ip_allowed_empty_allowlist_permits_all() -> None:
    networks, hosts = parse_ip_allowlist("")
    assert is_ip_allowed("203.0.113.1", networks=networks, hosts=hosts)


def test_parse_single_host_as_host_not_network() -> None:
    networks, hosts = parse_ip_allowlist("127.0.0.1/32")
    assert len(networks) == 0
    assert ipaddress.ip_address("127.0.0.1") in hosts


def _make_request(
    *,
    client_host: str | None = "203.0.113.10",
    headers: dict[str, str] | None = None,
) -> Request:
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "path": "/",
        "raw_path": b"/",
        "query_string": b"",
        "headers": [
            (key.lower().encode(), value.encode()) for key, value in (headers or {}).items()
        ],
        "client": (client_host, 12345) if client_host else None,
        "server": ("testserver", 80),
        "scheme": "http",
        "root_path": "",
    }
    return Request(scope)


def test_extract_client_ip_without_trusted_proxy() -> None:
    request = _make_request(client_host="203.0.113.10")
    assert extract_client_ip(request) == "203.0.113.10"


def test_extract_client_ip_honors_forwarded_for_from_trusted_proxy() -> None:
    request = _make_request(
        client_host="10.0.0.1",
        headers={"X-Forwarded-For": "198.51.100.20, 10.0.0.2"},
    )
    assert extract_client_ip(request, trusted_proxy_ips="10.0.0.0/8") == "198.51.100.20"


def test_extract_client_ip_ignores_forwarded_for_from_untrusted_proxy() -> None:
    request = _make_request(
        client_host="203.0.113.10",
        headers={"X-Forwarded-For": "198.51.100.20"},
    )
    assert extract_client_ip(request, trusted_proxy_ips="10.0.0.0/8") == "203.0.113.10"


def test_extract_client_ip_unknown_when_client_missing() -> None:
    request = _make_request(client_host=None)
    assert extract_client_ip(request) == "unknown"


def test_is_ip_allowed_rejects_unknown_and_malformed() -> None:
    networks, hosts = parse_ip_allowlist("127.0.0.1")
    assert not is_ip_allowed("unknown", networks=networks, hosts=hosts)
    assert not is_ip_allowed("not-an-ip", networks=networks, hosts=hosts)


def test_parse_trusted_proxy_networks_alias() -> None:
    assert parse_trusted_proxy_networks("127.0.0.1") == parse_ip_allowlist("127.0.0.1")
