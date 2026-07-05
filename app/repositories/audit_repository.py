from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit_event import AuditEvent


class AuditRepository:
    """Write-only audit repository — no update or delete operations."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def record(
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
    ) -> AuditEvent:
        event = AuditEvent(
            action=action,
            actor_type=actor_type,
            actor_hash=actor_hash,
            resource_type=resource_type,
            resource_id=resource_id,
            correlation_id=correlation_id,
            client_ip=client_ip,
            details=details or {},
        )
        self._session.add(event)
        await self._session.flush()
        return event
