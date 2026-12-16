"""Biller integration tables."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import JSON, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.shared.db import Base


class BillerCallback(Base):
    """Raw biller callback record with database-enforced deduplication."""

    __tablename__ = "biller_callbacks"
    __table_args__ = (
        UniqueConstraint("biller", "external_ref", name="uq_biller_callbacks_biller_external_ref"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    biller: Mapped[str] = mapped_column(String(32))
    external_ref: Mapped[str] = mapped_column(String(200))
    paylink_reference: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20))
    payload: Mapped[dict] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))
    duplicate_count: Mapped[int] = mapped_column(default=0, server_default="0")
    received_at: Mapped[datetime]
