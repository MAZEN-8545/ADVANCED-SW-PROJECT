"""Read-only recipient directory boundary for Notifications."""

from __future__ import annotations

from typing import Protocol
from uuid import UUID

from sqlalchemy.orm import Session

from .observers import Recipient


class RecipientDirectory(Protocol):
    """Resolve a recipient's contact details from their account ID.

    Returns ``None`` when no account exists for the supplied ID, so concrete
    adapters translate module-specific not-found errors into ``None``. They
    live outside the Notifications package so Notifications does not depend on
    another module's ORM models.
    """

    def lookup(self, session: Session, account_id: UUID) -> Recipient | None: ...
