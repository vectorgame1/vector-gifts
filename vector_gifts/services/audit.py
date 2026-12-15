"""Append-only audit event helper."""
from sqlalchemy.ext.asyncio import AsyncSession
from vector_gifts.db.models import AuditEvent

async def record_event(session: AsyncSession, *, actor: str, action: str,
                       target_type: str, target_id: str, details: str = "") -> None:
    session.add(AuditEvent(actor=actor, action=action, target_type=target_type,
                           target_id=str(target_id), details=details[:4000]))
