from __future__ import annotations

from fastapi import FastAPI, Request

from app.api.deps import verify_api_key
from app.core.config import get_settings
from app.core.security.api_key import hash_api_key


async def override_verify_api_key(request: Request) -> str:
    """Satisfy router-level API key auth without header checks."""
    api_key = get_settings().API_KEY
    request.state.api_key = api_key
    request.state.api_key_hash = hash_api_key(api_key)
    return api_key


def apply_api_key_auth_override(app: FastAPI) -> None:
    app.dependency_overrides[verify_api_key] = override_verify_api_key


def clear_api_key_auth_override(app: FastAPI) -> None:
    app.dependency_overrides.pop(verify_api_key, None)
