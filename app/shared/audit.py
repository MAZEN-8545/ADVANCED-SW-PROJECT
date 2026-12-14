"""Append-only audit trail shared by every module (US-30, FR-25, NFR-5).

Each row answers who did what, when and why. The ORM rejects updates and deletes,
and no HTTP route mutates or removes a row. Callers write inside their own
transaction so a money movement and its audit record commit or roll back together.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import JSON, DateTime, Index, String, event
from sqlalchemy.orm import Mapped, mapped_column

from app.shared.db import Base


class AuditImmutableError(RuntimeError):
    """Raised when application code tries to edit or delete an audit entry."""


class AuditEntry(Base):
    __tablename__ = "audit_log"
    __table_args__ = (
        Index("ix_audit_log_object", "object_type", "object_id"),
        Index("ix_audit_log_occurred", "occurred_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    actor_id: Mapped[UUID | None]
    actor_role: Mapped[str] = mapped_column(String(20))
    action: Mapped[str] = mapped_column(String(60))
    reason: Mapped[str | None] = mapped_column(String(200))
    object_type: Mapped[str] = mapped_column(String(40))
    object_id: Mapped[str] = mapped_column(String(64))
    details: Mapped[dict[str, Any]] = mapped_column(JSON)


@event.listens_for(AuditEntry, "before_update")
def _reject_update(_mapper, _connection, _target) -> None:
    raise AuditImmutableError("audit entries are append-only")


@event.listens_for(AuditEntry, "before_delete")
def _reject_delete(_mapper, _connection, _target) -> None:
    raise AuditImmutableError("audit entries are append-only")


def record_audit(
    session,
    *,
    actor_id: UUID | None,
    actor_role: str,
    action: str,
    object_type: str,
    object_id: str | UUID,
    reason: str | None = None,
    details: dict[str, Any] | None = None,
    occurred_at: datetime | None = None,
) -> AuditEntry:
    """Append one row in the caller's transaction; actor_id is None for system work."""
    entry = AuditEntry(
        occurred_at=occurred_at or datetime.now(UTC),
        actor_id=actor_id,
        actor_role=actor_role,
        action=action,
        reason=reason,
        object_type=object_type,
        object_id=str(object_id),
        details=details or {},
    )
    session.add(entry)
    return entry
