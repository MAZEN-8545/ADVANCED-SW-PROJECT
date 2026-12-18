"""Tables owned by Fraud Checks.

Fraud Checks owns the attempt ledger used by the velocity rule and the singleton
runtime configuration document (FR-24). Cross-module references use plain UUIDs
and have no foreign keys, matching ADR 003.
"""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import JSON, CheckConstraint, DateTime, Index, Integer, Numeric, String, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.shared.db import Base

MONEY = Numeric(14, 2)


class FraudAttempt(Base):
    """One new payment attempt that reached the fraud decision (A11)."""

    __tablename__ = "fraud_attempts"
    __table_args__ = (
        Index("ix_fraud_attempts_payer_attempted", "payer_id", "attempted_at"),
    )

    reference: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    payer_id: Mapped[UUID] = mapped_column(Uuid)
    amount: Mapped[Decimal] = mapped_column(MONEY)
    attempted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    rejection_reason: Mapped[str | None] = mapped_column(String(200))


class FraudConfig(Base):
    """The single current fraud/limits configuration document."""

    __tablename__ = "fraud_config"
    __table_args__ = (CheckConstraint("id = 1", name="ck_fraud_config_singleton"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    payload: Mapped[dict] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_by: Mapped[UUID | None] = mapped_column(Uuid, nullable=True, default=None)


# Convenience alias matching the vocabulary used in the requirements diagram.
PaymentAttempt = FraudAttempt

