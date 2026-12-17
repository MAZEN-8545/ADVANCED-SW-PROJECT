"""Read-only recipient directory boundary for Notifications."""

from __future__ import annotations

from typing import Protocol
from uuid import UUID

from sqlalchemy.orm import Session

from .observers import Recipient

"""It returns the existing Recipient DTO and None when no account is found.
 It does not import any Accounts/Wallet ORM models; concrete adapters belong outside Notifications"""
class RecipientDirectory(Protocol):
    """Resolve a recipient's contact details from their account ID.

    Returns ``None`` when no account exists for the supplied ID. Concrete
    implementations live outside the Notifications package so Notifications
    does not depend on another module's ORM models.
    """

    def lookup(self, session: Session, account_id: UUID) -> Recipient | None: ...
