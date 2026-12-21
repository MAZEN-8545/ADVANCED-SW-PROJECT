"""Broker-owned inbox/deduplication table."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.shared.db import Base


class BrokerProcessedMessage(Base):
    """One successfully processed broker event; primary key enforces idempotency."""

    __tablename__ = "broker_processed_messages"

    message_id: Mapped[UUID] = mapped_column(primary_key=True)
    event_type: Mapped[str] = mapped_column(String(100))
    processed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
