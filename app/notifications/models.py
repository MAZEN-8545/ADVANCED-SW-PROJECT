"""Tables owned by Notifications."""

from datetime import datetime
from enum import StrEnum
from uuid import UUID

from sqlalchemy import DateTime, Enum, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.shared.db import Base

from .observers import NotificationChannel


class NotificationStatus(StrEnum):
    PENDING = "PENDING"
    SENT = "SENT"
    UNDELIVERED = "UNDELIVERED"


CHANNEL = Enum(
    NotificationChannel,
    values_callable=lambda channels: [channel.value for channel in channels],
    native_enum=False,
    create_constraint=True,
    name="notification_channel",
)

STATUS = Enum(
    NotificationStatus,
    values_callable=lambda statuses: [status.value for status in statuses],
    native_enum=False,
    create_constraint=True,
    name="notification_status",
)

UTC_TIMESTAMP = DateTime(timezone=True)


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (
        UniqueConstraint("notice_id", "channel", name="uq_notifications_notice_channel"),
        Index("ix_notifications_reference", "reference"),
        Index("ix_notifications_status_next_retry", "status", "next_retry_at"),
    )
    # to keep record for each channel separated
    id: Mapped[UUID] = mapped_column(primary_key=True)
    notice_id: Mapped[UUID]
    reference: Mapped[UUID]
    recipient_account_id: Mapped[UUID]
    channel: Mapped[NotificationChannel] = mapped_column(CHANNEL)
    template_code: Mapped[str] = mapped_column(String(40))
    content: Mapped[str] = mapped_column(Text)
    status: Mapped[NotificationStatus] = mapped_column(STATUS)
    attempt_count: Mapped[int] = mapped_column(default=0)
    last_attempt_at: Mapped[datetime | None] = mapped_column(UTC_TIMESTAMP)
    next_retry_at: Mapped[datetime | None] = mapped_column(UTC_TIMESTAMP)
    last_error: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(UTC_TIMESTAMP)
