"""Tables owned by Payment Processing."""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.shared.db import Base

from .state import PaymentStatus

MONEY = Numeric(14, 2)
STATUS = Enum(
    PaymentStatus,
    values_callable=lambda states: [state.value for state in states],
    native_enum=False,
    create_constraint=True,
    name="payment_status",
)
UTC_TIMESTAMP = DateTime(timezone=True)
KEY_CONSTRAINT = "uq_payments_payer_idempotency_key"


class BillInquiry(Base):
    __tablename__ = "payment_inquiries"

    reference: Mapped[UUID] = mapped_column(primary_key=True)
    payer_id: Mapped[UUID]
    service_id: Mapped[str] = mapped_column(String(100))
    biller_code: Mapped[str] = mapped_column(String(100))
    customer_identifier: Mapped[str] = mapped_column(String(200))
    fields: Mapped[dict[str, str]] = mapped_column(JSON)
    customer_sets_amount: Mapped[bool]
    customer_name: Mapped[str | None] = mapped_column(String(200))
    currency: Mapped[str | None] = mapped_column(String(3))
    amount: Mapped[Decimal] = mapped_column(MONEY)
    fee: Mapped[Decimal] = mapped_column(MONEY)
    commission: Mapped[Decimal] = mapped_column(MONEY)
    expires_at: Mapped[datetime] = mapped_column(UTC_TIMESTAMP)


class Payment(Base):
    __tablename__ = "payments"
    __table_args__ = (
        UniqueConstraint("payer_id", "idempotency_key", name=KEY_CONSTRAINT),
        CheckConstraint(
            "amount > 0 AND fee >= 0 AND commission BETWEEN 0 AND fee", name="ck_payment_amounts"
        ),
        CheckConstraint("query_attempts >= 0", name="ck_payment_query_attempts"),
        Index("ix_payments_status_deadline", "status", "biller_deadline"),
        Index("ix_payments_status_query_due", "status", "next_query_at"),
        Index("ix_payments_payer_created", "payer_id", "created_at"),
    )

    reference: Mapped[UUID] = mapped_column(primary_key=True)
    payer_id: Mapped[UUID]
    inquiry_reference: Mapped[UUID] = mapped_column(ForeignKey("payment_inquiries.reference"))
    idempotency_key: Mapped[str] = mapped_column(String(100))
    biller_code: Mapped[str] = mapped_column(String(100))
    biller_reference: Mapped[str | None] = mapped_column(String(200))
    amount: Mapped[Decimal] = mapped_column(MONEY)
    fee: Mapped[Decimal] = mapped_column(MONEY)
    commission: Mapped[Decimal] = mapped_column(MONEY)
    status: Mapped[PaymentStatus] = mapped_column(STATUS)
    reason: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(UTC_TIMESTAMP)
    updated_at: Mapped[datetime] = mapped_column(UTC_TIMESTAMP)
    biller_deadline: Mapped[datetime | None] = mapped_column(UTC_TIMESTAMP)
    unknown_at: Mapped[datetime | None] = mapped_column(UTC_TIMESTAMP)
    retry_minutes: Mapped[list[int] | None] = mapped_column(JSON, nullable=True)
    query_attempts: Mapped[int] = mapped_column(default=0)
    next_query_at: Mapped[datetime | None] = mapped_column(UTC_TIMESTAMP)
    query_lease_until: Mapped[datetime | None] = mapped_column(UTC_TIMESTAMP)
    query_token: Mapped[UUID | None]

    @property
    def total(self) -> Decimal:
        return self.amount + self.fee


class PaymentEvent(Base):
    __tablename__ = "payment_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    reference: Mapped[UUID] = mapped_column(ForeignKey("payments.reference"), index=True)
    kind: Mapped[str] = mapped_column(String(40))
    source: Mapped[str] = mapped_column(String(40))
    occurred_at: Mapped[datetime] = mapped_column(UTC_TIMESTAMP)
    from_status: Mapped[str | None] = mapped_column(String(20))
    to_status: Mapped[str | None] = mapped_column(String(20))
    reason: Mapped[str | None] = mapped_column(String(200))
    details: Mapped[dict] = mapped_column(JSON)


class RefundRequest(Base):
    __tablename__ = "payment_refund_requests"

    # This phase supports one full refund per payment, not partial refunds.
    reference: Mapped[UUID] = mapped_column(ForeignKey("payments.reference"), primary_key=True)
    reason: Mapped[str] = mapped_column(String(200))
    requested_at: Mapped[datetime] = mapped_column(UTC_TIMESTAMP)
    approved_by: Mapped[UUID | None]
    approved_at: Mapped[datetime | None] = mapped_column(UTC_TIMESTAMP)
    refunded_amount: Mapped[Decimal | None] = mapped_column(MONEY)


# - status tells us whether the payment succeeded, failed, or is in another state.
# - reason can store the human-readable failure reason returned by the biller adapter
class NotificationOutbox(Base):
    __tablename__ = "payment_notification_outbox"
    __table_args__ = (
        Index("ix_payment_notification_outbox_pending_due", "published_at", "due_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    reference: Mapped[UUID] = mapped_column(ForeignKey("payments.reference"), index=True)
    kind: Mapped[str] = mapped_column(String(40))
    reason: Mapped[str | None] = mapped_column(String(200))
    due_at: Mapped[datetime] = mapped_column(UTC_TIMESTAMP, index=True)
    publish_token: Mapped[UUID | None] = mapped_column(nullable=True)
    publish_lease_until: Mapped[datetime | None] = mapped_column(UTC_TIMESTAMP)
    publish_attempts: Mapped[int] = mapped_column(default=0, server_default="0")
    last_publish_error: Mapped[str | None] = mapped_column(String(500))
    published_at: Mapped[datetime | None] = mapped_column(UTC_TIMESTAMP)
