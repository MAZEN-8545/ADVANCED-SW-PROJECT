"""Accounts and Wallet ORM models.

Balances are never stored on the wallet. They are derived from the append-only ledger:
available = sum(available_delta), held = sum(held_delta).
"""

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Numeric,
    String,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.shared.db import Base


class AccountKind(StrEnum):
    CUSTOMER = "CUSTOMER"
    AGENT = "AGENT"
    PLATFORM = "PLATFORM"


class AccountStatus(StrEnum):
    ACTIVE = "ACTIVE"
    BLOCKED = "BLOCKED"


class VerificationLevel(StrEnum):
    BASIC = "BASIC"
    VERIFIED = "VERIFIED"


class HoldStatus(StrEnum):
    HELD = "HELD"
    CAPTURED = "CAPTURED"
    RELEASED = "RELEASED"


class LedgerEntryType(StrEnum):
    TOP_UP = "TOP_UP"
    PAYMENT_HOLD = "PAYMENT_HOLD"
    HOLD_RELEASE = "HOLD_RELEASE"
    PAYMENT_CAPTURE = "PAYMENT_CAPTURE"
    REFUND = "REFUND"
    FEE_INCOME = "FEE_INCOME"
    COMMISSION_CREDIT = "COMMISSION_CREDIT"
    COMMISSION_DEBIT = "COMMISSION_DEBIT"


def _enum(enum_class: type[StrEnum], length: int) -> Enum:
    """Store enum values in a VARCHAR column instead of a PostgreSQL enum type."""
    return Enum(
        enum_class,
        native_enum=False,
        length=length,
        values_callable=lambda members: [member.value for member in members],
    )


MONEY = Numeric(14, 2)


class Account(Base):
    """Customer, agent or platform account stored in one table."""

    __tablename__ = "accounts"
    __mapper_args__ = {"polymorphic_on": "kind"}

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    kind: Mapped[AccountKind] = mapped_column(_enum(AccountKind, 20))
    display_name: Mapped[str] = mapped_column(String(100))
    phone_number: Mapped[str | None] = mapped_column(String(20), unique=True)
    email: Mapped[str | None] = mapped_column(String(120))
    status: Mapped[AccountStatus] = mapped_column(
        _enum(AccountStatus, 10), default=AccountStatus.ACTIVE, server_default="ACTIVE"
    )
    blocked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    block_reason: Mapped[str | None] = mapped_column(String(200))


class Customer(Account):
    __mapper_args__ = {"polymorphic_identity": AccountKind.CUSTOMER}

    registered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    verification_level: Mapped[VerificationLevel | None] = mapped_column(
        _enum(VerificationLevel, 20),
        default=VerificationLevel.BASIC,
        server_default="BASIC",
    )


class Wallet(Base):
    """One EGP wallet per account. It stores no balance; see LedgerEntry."""

    __tablename__ = "wallets"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounts.id", name="fk_wallets_account_id"), unique=True
    )
    currency: Mapped[str] = mapped_column(String(3), default="EGP", server_default="EGP")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class LedgerEntry(Base):
    """One immutable money movement. Deltas are signed and may touch both balances."""

    __tablename__ = "ledger_entries"
    __table_args__ = (
        CheckConstraint(
            "NOT (available_delta = 0 AND held_delta = 0)",
            name="ck_ledger_entries_moves_money",
        ),
        Index("ix_ledger_entries_wallet_created", "wallet_id", "created_at"),
        Index(
            "uq_ledger_entries_payment_step",
            "wallet_id",
            "reference",
            "type",
            unique=True,
            postgresql_where=text("type IN ('PAYMENT_HOLD', 'HOLD_RELEASE', 'PAYMENT_CAPTURE')"),
            sqlite_where=text("type IN ('PAYMENT_HOLD', 'HOLD_RELEASE', 'PAYMENT_CAPTURE')"),
        ),
        Index(
            "uq_ledger_entries_refund",
            "wallet_id",
            "reference",
            unique=True,
            postgresql_where=text("type = 'REFUND'"),
            sqlite_where=text("type = 'REFUND'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    wallet_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("wallets.id", name="fk_ledger_entries_wallet_id")
    )
    type: Mapped[LedgerEntryType] = mapped_column(_enum(LedgerEntryType, 30))
    available_delta: Mapped[Decimal] = mapped_column(MONEY)
    held_delta: Mapped[Decimal] = mapped_column(MONEY)
    reference: Mapped[str | None] = mapped_column(String(64))
    description: Mapped[str] = mapped_column(String(200), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FundsHold(Base):
    """Money reserved for one payment while it is being processed."""

    __tablename__ = "funds_holds"
    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_funds_holds_positive_amount"),
        UniqueConstraint(
            "wallet_id",
            "payment_reference",
            name="uq_funds_holds_wallet_reference",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    wallet_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("wallets.id", name="fk_funds_holds_wallet_id")
    )
    payment_reference: Mapped[str] = mapped_column(String(64))
    amount: Mapped[Decimal] = mapped_column(MONEY)
    status: Mapped[HoldStatus] = mapped_column(
        _enum(HoldStatus, 10), default=HoldStatus.HELD, server_default="HELD"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
