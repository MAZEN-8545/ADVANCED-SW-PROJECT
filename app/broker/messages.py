"""Versioned broker message envelopes.

The event ID is the durable ``PaymentNotice.id`` so producer retries and
consumer redeliveries retain one stable identity across the outbox and broker.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

PAYMENT_NOTIFICATION_REQUESTED = "payment.notification.requested"
EVENT_VERSION = 1


class NotificationRequestedPayload(BaseModel):
    """The existing Payment/Notifications contract carried as event data."""

    model_config = ConfigDict(extra="forbid")

    reference: UUID
    recipient: UUID
    kind: str = Field(min_length=1, max_length=40)
    reason: str | None = Field(default=None, max_length=200)


class MessageEnvelope(BaseModel):
    """Durable event envelope with stable ID, type and schema version."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    type: Literal["payment.notification.requested"]
    version: Literal[1] = EVENT_VERSION
    occurred_at: datetime
    payload: NotificationRequestedPayload

    @field_validator("occurred_at")
    @classmethod
    def aware_timestamp(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("occurred_at must be timezone-aware")
        return value

    def to_json(self) -> str:
        return self.model_dump_json()

    @classmethod
    def from_json(cls, body: str | bytes) -> MessageEnvelope:
        return cls.model_validate_json(body)
