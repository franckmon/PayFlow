from __future__ import annotations

import ipaddress

from starlette.requests import Request

IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network
IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address


def parse_ip_allowlist(
    raw: str,
) -> tuple[frozenset[IPNetwork], frozenset[IPAddress]]:
    """Parse comma-separated CIDRs and host IPs without expanding networks."""
    networks: set[IPNetwork] = set()
    hosts: set[IPAddress] = set()
    for item in raw.split(","):
        value = item.strip()
        if not value:
            continue
        try:
            network = ipaddress.ip_network(value, strict=False)
            if network.num_addresses == 1:
                hosts.add(network.network_address)
            else:
                networks.add(network)
        except ValueError:
            hosts.add(ipaddress.ip_address(value))
    return frozenset(networks), frozenset(hosts)


def parse_trusted_proxy_networks(
    raw: str,
) -> tuple[frozenset[IPNetwork], frozenset[IPAddress]]:
    return parse_ip_allowlist(raw)


def _direct_client_ip(request: Request) -> str:
    if request.client is not None and request.client.host:
        return request.client.host
    return "unknown"


def _is_trusted_proxy(
    ip_str: str,
    *,
    networks: frozenset[IPNetwork],
    hosts: frozenset[IPAddress],
) -> bool:
    if ip_str == "unknown":
        return False
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    if ip in hosts:
        return True
    return any(ip in network for network in networks)


def extract_client_ip(
    request: Request,
    *,
    trusted_proxy_ips: str = "",
) -> str:
    """Resolve the client IP, honoring X-Forwarded-For only from trusted proxies."""
    direct_ip = _direct_client_ip(request)
    if not trusted_proxy_ips.strip():
        return direct_ip

    networks, hosts = parse_trusted_proxy_networks(trusted_proxy_ips)
    if not _is_trusted_proxy(direct_ip, networks=networks, hosts=hosts):
        return direct_ip

    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return direct_ip


def is_ip_allowed(
    client_ip: str,
    *,
    networks: frozenset[IPNetwork],
    hosts: frozenset[IPAddress],
) -> bool:
    if not networks and not hosts:
        return True
    if client_ip == "unknown":
        return False
    try:
        ip = ipaddress.ip_address(client_ip)
    except ValueError:
        return False
    if ip in hosts:
        return True
    return any(ip in network for network in networks)
