"""Database-owned fee configuration tables (Slice F, FR-24).

The whole validated ``FeesRules`` document lives in one singleton row. A second,
append-only table records who changed it and what the previous document was.
"""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import JSON, CheckConstraint, DateTime, Integer, String, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.shared.db import Base


class FeeConfig(Base):
    """The single current fee/promotion/commission document."""

    __tablename__ = "fee_config"
    __table_args__ = (CheckConstraint("id = 1", name="ck_fee_config_singleton"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    payload: Mapped[dict] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_by: Mapped[UUID | None] = mapped_column(Uuid)


class FeeConfigAudit(Base):
    """One immutable record per configuration save."""

    __tablename__ = "fee_config_audit"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    changed_by: Mapped[UUID | None] = mapped_column(Uuid)
    action: Mapped[str] = mapped_column(String(100))
    reason: Mapped[str] = mapped_column(String(200))
    version: Mapped[int] = mapped_column(Integer)
    payload: Mapped[dict] = mapped_column(JSON)
    previous_payload: Mapped[dict | None] = mapped_column(JSON)
