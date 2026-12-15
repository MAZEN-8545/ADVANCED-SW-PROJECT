"""Biller Catalog ORM models.

The Catalog owns biller, service and input-field data. Payment Processing stores
`service_id` and `biller_code` as plain strings (ADR 003), so this module never adds
a foreign key to another module's tables.

`BillerService.public_id` is the stable string identifier that the Catalog adapter
returns as `PayableService.service_id`; it is unique across the whole catalog.
Records are soft-disabled through `active` and are never deleted.

Timestamps follow the Accounts & Wallet convention: the database supplies both
defaults, and the future admin service sets `updated_at` when it edits a row (there
is no ORM `onupdate`).
"""

import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    Uuid,
    false,
    func,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.shared.db import Base


class BillerCategory(StrEnum):
    ELECTRICITY = "ELECTRICITY"
    WATER = "WATER"
    MOBILE = "MOBILE"
    INTERNET = "INTERNET"


class IntegrationStyle(StrEnum):
    REST_SYNC = "REST_SYNC"
    SOAP_XML = "SOAP_XML"
    REST_ASYNC_CALLBACK = "REST_ASYNC_CALLBACK"
    BATCH_FILE = "BATCH_FILE"


def _enum(enum_class: type[StrEnum], length: int) -> Enum:
    """Store enum values in a VARCHAR column instead of a PostgreSQL enum type."""
    return Enum(
        enum_class,
        native_enum=False,
        length=length,
        values_callable=lambda members: [member.value for member in members],
    )


MONEY = Numeric(14, 2)


class Biller(Base):
    """An organisation that issues bills, such as ElectroCo."""

    __tablename__ = "billers"
    __table_args__ = (UniqueConstraint("code", name="uq_billers_code"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(120))
    category: Mapped[BillerCategory] = mapped_column(_enum(BillerCategory, 20))
    # A biller can be registered before its integration style is chosen, so this is optional.
    integration_style: Mapped[IntegrationStyle | None] = mapped_column(_enum(IntegrationStyle, 24))
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BillerService(Base):
    """One payable service of a biller, with its amount limits and identifier field."""

    __tablename__ = "biller_services"
    __table_args__ = (
        UniqueConstraint("public_id", name="uq_biller_services_public_id"),
        CheckConstraint("min_amount > 0", name="ck_biller_services_min_amount_positive"),
        CheckConstraint(
            "max_amount >= min_amount", name="ck_biller_services_max_amount_not_below_min"
        ),
        Index("ix_biller_services_biller_id", "biller_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    biller_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("billers.id", name="fk_biller_services_biller_id")
    )
    public_id: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(120))
    identifier_field: Mapped[str] = mapped_column(String(64))
    customer_sets_amount: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false()
    )
    min_amount: Mapped[Decimal] = mapped_column(MONEY)
    max_amount: Mapped[Decimal] = mapped_column(MONEY)
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ServiceInputField(Base):
    """One customer input for a service, in display order; required unless marked optional."""

    __tablename__ = "service_input_fields"
    __table_args__ = (
        UniqueConstraint("service_id", "name", name="uq_service_input_fields_service_id_name"),
        CheckConstraint(
            "display_order >= 0", name="ck_service_input_fields_display_order_non_negative"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    service_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("biller_services.id", name="fk_service_input_fields_service_id")
    )
    name: Mapped[str] = mapped_column(String(64))
    label: Mapped[str] = mapped_column(String(120))
    validation_pattern: Mapped[str | None] = mapped_column(String(255))
    display_order: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    is_required: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
