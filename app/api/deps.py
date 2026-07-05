from collections.abc import AsyncGenerator

from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.security.api_key import hash_api_key, verify_api_key_match
from app.core.security.client_ip import extract_client_ip, is_ip_allowed
from app.core.security.ops_key import verify_ops_key_match
from app.db.session import get_session
from app.services.payment_service import PaymentService


async def verify_api_key(
    request: Request,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> str:
    if not x_api_key:
        raise HTTPException(status_code=401, detail="Invalid or missing API key")

    settings = get_settings()
    if not verify_api_key_match(x_api_key, settings.API_KEY):
        raise HTTPException(status_code=401, detail="Invalid or missing API key")

    request.state.api_key = x_api_key
    request.state.api_key_hash = hash_api_key(x_api_key)
    return x_api_key


async def verify_ops_key(
    request: Request,
    x_ops_key: str | None = Header(default=None, alias="X-Ops-Key"),
) -> str:
    if not x_ops_key:
        raise HTTPException(status_code=401, detail="Invalid or missing ops key")

    settings = get_settings()
    if not verify_ops_key_match(x_ops_key, settings.OPS_API_KEY):
        raise HTTPException(status_code=401, detail="Invalid or missing ops key")

    request.state.ops_key = x_ops_key
    request.state.ops_key_hash = hash_api_key(x_ops_key)
    return x_ops_key


async def verify_ops_network_access(request: Request) -> None:
    """Restrict ops surface to allowlisted IPs and/or mTLS gateway header."""
    settings = get_settings()
    client_ip = extract_client_ip(request, trusted_proxy_ips=settings.TRUSTED_PROXY_IPS)
    networks, hosts = settings.ops_allowed_networks

    if (networks or hosts) and not is_ip_allowed(
        client_ip,
        networks=networks,
        hosts=hosts,
    ):
        raise HTTPException(status_code=403, detail="Ops API access denied from this network")

    if settings.OPS_MTLS_HEADER.strip():
        header_value = request.headers.get(settings.OPS_MTLS_HEADER)
        if header_value != settings.OPS_MTLS_HEADER_VALUE:
            raise HTTPException(status_code=403, detail="Ops API mTLS verification failed")


def get_correlation_id(request: Request) -> str | None:
    return getattr(request.state, "correlation_id", None)


def get_client_ip(request: Request) -> str:
    settings = get_settings()
    return extract_client_ip(request, trusted_proxy_ips=settings.TRUSTED_PROXY_IPS)


def get_api_key_hash(request: Request) -> str:
    return getattr(request.state, "api_key_hash", "")


def get_ops_key_hash(request: Request) -> str:
    return getattr(request.state, "ops_key_hash", "")


async def get_payment_service(
    session: AsyncSession = Depends(get_session),
) -> AsyncGenerator[PaymentService, None]:
    yield PaymentService(session)
