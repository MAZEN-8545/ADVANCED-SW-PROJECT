"""Recipient directory boundary for Notifications.

Accounts/Wallet owns account rows with nullable phone_number and email fields.
Notifications depends only on this small read-only Protocol, which returns the
existing Recipient DTO rather than an Accounts/Wallet ORM model.
"""

import inspect
from typing import get_type_hints
from uuid import UUID

from sqlalchemy.orm import Session

from app.notifications.directory import RecipientDirectory
from app.notifications.observers import Recipient


def test_recipient_directory_exposes_lookup_signature():
    signature = inspect.signature(RecipientDirectory.lookup)

    assert list(signature.parameters) == ["self", "session", "account_id"]


def test_recipient_directory_lookup_types():
    hints = get_type_hints(RecipientDirectory.lookup)

    assert hints["session"] is Session
    assert hints["account_id"] is UUID
    assert hints["return"] == Recipient | None
