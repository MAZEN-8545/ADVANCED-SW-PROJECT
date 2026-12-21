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


class TopUpMethod(StrEnum):
    SIMULATED_CARD = "SIMULATED_CARD"
    AGENT_CASH = "AGENT_CASH"


class TopUpStatus(StrEnum):
    PENDING = "PENDING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


def _enum(enum_class: type[StrEnum], length: int) -> Enum:
    """Store enum values in a VARCHAR column instead of a PostgreSQL enum type."""
    return Enum(
        enum_class,
        native_enum=False,
        length=length,
        values_callable=lambda members: [member.value for member in members],
    )


MONEY = Numeric(14, 2)

# Seeded by migration 0009. Fixed ids make the platform wallet resolvable without a
# lookup table and keep settlement deterministic across environments.
PLATFORM_ACCOUNT_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")
PLATFORM_WALLET_ID = uuid.UUID("00000000-0000-0000-0000-000000000002")

"""Payment Processing, on the other hand, has a payer_id
that identifies the account involved in the payment."""


class Account(Base):
    """Customer, agent or platform account stored in one table."""

    __tablename__ = "accounts"
    __mapper_args__ = {"polymorphic_on": "kind"}
    __table_args__ = (
        Index("uq_accounts_terminal_code", "terminal_code", unique=True),
        CheckConstraint(
            "kind <> 'AGENT' OR ("
            "terminal_code IS NOT NULL AND shop_name IS NOT NULL AND shop_address IS NOT NULL"
            ")",
            name="ck_accounts_agent_shop_details",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    kind: Mapped[AccountKind] = mapped_column(_enum(AccountKind, 20))
    display_name: Mapped[str] = mapped_column(String(100))
    phone_number: Mapped[str | None] = mapped_column(String(20), unique=True)
    # Self-service accounts store only a salted PBKDF2 hash. Nullable so existing
    # passwordless rows stay readable until an operator provisions a password.
    password_hash: Mapped[str | None] = mapped_column(String(255))
    email: Mapped[str | None] = mapped_column(String(120))
    status: Mapped[AccountStatus] = mapped_column(
        _enum(AccountStatus, 10), default=AccountStatus.ACTIVE, server_default="ACTIVE"
    )
    blocked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    block_reason: Mapped[str | None] = mapped_column(String(200))
    verification_level: Mapped[VerificationLevel | None] = mapped_column(
        _enum(VerificationLevel, 20),
        default=VerificationLevel.BASIC,
        server_default="BASIC",
    )
    # Agent shop profile. Nullable because customers and platform accounts do not use it;
    # ck_accounts_agent_shop_details requires it for AGENT rows.
    terminal_code: Mapped[str | None] = mapped_column(String(30))
    shop_name: Mapped[str | None] = mapped_column(String(100))
    shop_address: Mapped[str | None] = mapped_column(String(200))

    def is_blocked_at(self, at: datetime) -> bool:
        """A24: permanent support blocks and temporary fraud blocks both reject money-in.

        A block with ``blocked_until`` is temporary: it restricts operations only until
        that instant, even while the stored status remains ``BLOCKED``. A block with no
        expiry is permanent until an explicit unblock changes the status.
        """
        if self.blocked_until is not None:
            until = self.blocked_until
            if until.tzinfo is None:
                until = until.replace(tzinfo=UTC)
            if at.tzinfo is None:
                at = at.replace(tzinfo=UTC)
            return until > at
        return self.status is AccountStatus.BLOCKED


class Customer(Account):
    __mapper_args__ = {"polymorphic_identity": AccountKind.CUSTOMER}

    registered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )


class Agent(Account):
    """A shop terminal account. Agents use the verified payment limits (A13)."""

    __mapper_args__ = {"polymorphic_identity": AccountKind.AGENT}


class Platform(Account):
    """The PayLink-owned account that receives fee income (seeded by migration 0009)."""

    __mapper_args__ = {"polymorphic_identity": AccountKind.PLATFORM}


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


class WalletTopUp(Base):
    """A card or agent-cash top-up, including its idempotency identity.

    A completed top-up links exactly one TOP_UP ledger entry; a declined card top-up stays
    FAILED with no ledger entry. The (wallet_id, idempotency_key) pair makes retries return
    the original result instead of crediting twice.
    """

    __tablename__ = "wallet_top_ups"
    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_wallet_top_ups_positive_amount"),
        UniqueConstraint(
            "wallet_id",
            "idempotency_key",
            name="uq_wallet_top_ups_wallet_idempotency",
        ),
        UniqueConstraint("reference", name="uq_wallet_top_ups_reference"),
        UniqueConstraint("ledger_entry_id", name="uq_wallet_top_ups_ledger_entry_id"),
        Index("ix_wallet_top_ups_wallet_created", "wallet_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    wallet_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("wallets.id", name="fk_wallet_top_ups_wallet_id")
    )
    initiated_by_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounts.id", name="fk_wallet_top_ups_initiated_by_id")
    )
    amount: Mapped[Decimal] = mapped_column(MONEY)
    method: Mapped[TopUpMethod] = mapped_column(_enum(TopUpMethod, 20))
    status: Mapped[TopUpStatus] = mapped_column(
        _enum(TopUpStatus, 10),
        default=TopUpStatus.PENDING,
        server_default="PENDING",
    )
    reference: Mapped[str] = mapped_column(String(64))
    idempotency_key: Mapped[str] = mapped_column(String(64))
    request_fingerprint: Mapped[str] = mapped_column(String(64))
    failure_reason: Mapped[str | None] = mapped_column(String(200))
    ledger_entry_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ledger_entries.id", name="fk_wallet_top_ups_ledger_entry_id")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
