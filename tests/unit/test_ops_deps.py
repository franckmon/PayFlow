from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from app.api.deps import verify_ops_key, verify_ops_network_access
from app.core.config import get_settings


@pytest.mark.asyncio
async def test_verify_ops_network_access_denied(monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    monkeypatch.setenv("OPS_ALLOWED_IPS", "10.0.0.0/8")
    get_settings.cache_clear()
    request = MagicMock()
    request.headers = {}

    # Act / Assert
    with (
        patch("app.api.deps.extract_client_ip", return_value="192.168.1.1"),
        pytest.raises(HTTPException) as exc_info,
    ):
        await verify_ops_network_access(request)

    assert exc_info.value.status_code == 403
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_verify_ops_network_access_mtls_mismatch(monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    monkeypatch.setenv("OPS_MTLS_HEADER", "X-Client-Verified")
    monkeypatch.setenv("OPS_MTLS_HEADER_VALUE", "true")
    get_settings.cache_clear()
    request = MagicMock()
    request.headers = {"X-Client-Verified": "false"}

    # Act / Assert
    with pytest.raises(HTTPException) as exc_info:
        await verify_ops_network_access(request)

    assert exc_info.value.status_code == 403
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_verify_ops_key_rejects_missing_header() -> None:
    # Arrange
    request = MagicMock()

    # Act / Assert
    with pytest.raises(HTTPException) as exc_info:
        await verify_ops_key(request, x_ops_key=None)

    assert exc_info.value.status_code == 401
