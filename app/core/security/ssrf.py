import ipaddress
import socket
from urllib.parse import urlparse

BLOCKED_HOSTNAMES = frozenset(
    {
        "localhost",
        "metadata.google.internal",
        "metadata.goog",
    },
)


class UnsafeWebhookUrlError(ValueError):
    pass


def _is_private_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast


def _resolve_host_ips(hostname: str) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    try:
        infos = socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise UnsafeWebhookUrlError(f"cannot resolve webhook host: {hostname}") from exc

    ips: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        ips.append(ip)
    return ips


def _validate_host_is_public(normalized_host: str) -> None:
    """Reject internal TLDs, literal private IPs, and DNS names resolving to private space."""
    if normalized_host.endswith(".internal") or normalized_host.endswith(".local"):
        raise UnsafeWebhookUrlError(f"webhook host is not allowed: {normalized_host}")

    try:
        literal_ip = ipaddress.ip_address(normalized_host)
        if _is_private_ip(literal_ip):
            raise UnsafeWebhookUrlError("webhook_url must not target private or local addresses")
    except ValueError:
        for ip in _resolve_host_ips(normalized_host):
            if _is_private_ip(ip):
                raise UnsafeWebhookUrlError(
                    "webhook_url must not resolve to private or local addresses",
                ) from None


def validate_webhook_url(
    url: str,
    *,
    allowed_domains: frozenset[str] | None = None,
    require_https: bool = False,
) -> str:
    """Validate webhook URL host and resolved IPs."""
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise UnsafeWebhookUrlError("webhook_url must use http or https")
    if require_https and parsed.scheme != "https":
        raise UnsafeWebhookUrlError("webhook_url must use https in production")

    hostname = parsed.hostname
    if not hostname:
        raise UnsafeWebhookUrlError("webhook_url must include a hostname")

    normalized_host = hostname.lower().rstrip(".")
    if normalized_host in BLOCKED_HOSTNAMES:
        raise UnsafeWebhookUrlError(f"webhook host is not allowed: {hostname}")

    if allowed_domains:
        if not any(
            normalized_host == domain or normalized_host.endswith(f".{domain}")
            for domain in allowed_domains
        ):
            raise UnsafeWebhookUrlError(f"webhook host is not in allowlist: {hostname}")

    _validate_host_is_public(normalized_host)
    return url
