"""Persistent staff accounts for the separate Admin Portal.

Admin and support operators are deliberately stored outside ``accounts``: customers
and agents self-register, while staff accounts are provisioned only by an operator
through ``scripts/create_admin.py``. The API never offers public staff registration.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import Boolean, DateTime, Enum, String, Uuid, func, true
from sqlalchemy.orm import Mapped, mapped_column

from app.shared.db import Base


class AdminRole(StrEnum):
    ADMIN = "ADMIN"
    SUPPORT = "SUPPORT"


def _enum(enum_class: type[StrEnum], length: int) -> Enum:
    return Enum(
        enum_class,
        native_enum=False,
        length=length,
        values_callable=lambda members: [member.value for member in members],
    )


class AdminAccount(Base):
    """One provisioned staff login. Password hashes use the shared PBKDF2 helper."""

    __tablename__ = "admin_accounts"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    display_name: Mapped[str] = mapped_column(String(100))
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[AdminRole] = mapped_column(
        _enum(AdminRole, 10), default=AdminRole.ADMIN, server_default="ADMIN"
    )
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
