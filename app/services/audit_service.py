from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.audit_repository import AuditRepository


class AuditService:
    def __init__(self, session: AsyncSession) -> None:
        self._repo = AuditRepository(session)

    async def log(
        self,
        *,
        action: str,
        actor_type: str,
        actor_hash: str,
        resource_type: str,
        resource_id: str | None = None,
        correlation_id: str | None = None,
        client_ip: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        from app.core.config import get_settings

        if not get_settings().portfolio_extensions_enabled:
            return
        await self._repo.record(
            action=action,
            actor_type=actor_type,
            actor_hash=actor_hash,
            resource_type=resource_type,
            resource_id=resource_id,
            correlation_id=correlation_id,
            client_ip=client_ip,
            details=details or {},
        )
