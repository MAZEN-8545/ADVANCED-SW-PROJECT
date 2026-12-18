"""Tables owned by Reconciliation (FR-26, US-31 and US-36).

A settlement upload creates one immutable ``SettlementFile`` snapshot, its parsed
``SettlementRecord`` rows, a ``ReconciliationReport`` and the flagged
``ReconciliationDifference`` items. Support reviews differences without changing
the payment state. Cross-module references use plain UUIDs without foreign keys
(ADR 003).
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, synonym

from app.shared.db import Base

MONEY = Numeric(14, 2)


def _enum(enum_class: type[StrEnum], length: int, name: str) -> Enum:
    return Enum(
        enum_class,
        name=name,
        native_enum=False,
        length=length,
        values_callable=lambda members: [member.value for member in members],
    )


class SettlementFileStatus(StrEnum):
    """Lifecycle marker for a stored settlement file."""

    PROCESSED = "PROCESSED"
    FAILED = "FAILED"


class DifferenceType(StrEnum):
    """Kind of difference found during reconciliation."""

    MISSING_IN_PAYLINK = "MISSING_IN_PAYLINK"
    MISSING_IN_SETTLEMENT = "MISSING_IN_SETTLEMENT"
    STATUS_MISMATCH = "STATUS_MISMATCH"
    AMOUNT_MISMATCH = "AMOUNT_MISMATCH"
    DUPLICATE_IN_FILE = "DUPLICATE_IN_FILE"
    REFERENCE_MISMATCH = "REFERENCE_MISMATCH"


class DifferenceStatus(StrEnum):
    """Support review state of one flagged difference."""

    OPEN = "OPEN"
    REVIEWED = "REVIEWED"


class SettlementFile(Base):
    """One uploaded biller settlement snapshot."""

    __tablename__ = "reconciliation_files"
    __table_args__ = (
        Index("ix_reconciliation_files_biller_date", "biller_code", "settlement_date"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    biller_code: Mapped[str] = mapped_column(String(100))
    settlement_date: Mapped[date] = mapped_column(Date)
    file_name: Mapped[str] = mapped_column(String(255))
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), server_default=func.now()
    )
    status: Mapped[SettlementFileStatus] = mapped_column(
        _enum(SettlementFileStatus, 20, "settlement_file_status"),
        default=SettlementFileStatus.PROCESSED,
    )

    records: Mapped[list[SettlementRecord]] = relationship(
        back_populates="file", cascade="all, delete-orphan"
    )
    report: Mapped[ReconciliationReport | None] = relationship(back_populates="file")


class SettlementRecord(Base):
    """One validated settlement CSV data row."""

    __tablename__ = "reconciliation_items"
    __table_args__ = (
        CheckConstraint("row_number > 0", name="ck_reconciliation_items_row_number_positive"),
        CheckConstraint("amount > 0", name="ck_reconciliation_items_amount_positive"),
        Index("ix_reconciliation_items_file_row", "file_id", "row_number"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    file_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("reconciliation_files.id", ondelete="CASCADE")
    )
    row_number: Mapped[int] = mapped_column(Integer)
    biller_reference: Mapped[str] = mapped_column(String(200), default="")
    paylink_reference: Mapped[str] = mapped_column(String(200))
    amount: Mapped[Decimal] = mapped_column(MONEY)
    biller_status: Mapped[str] = mapped_column(String(20))
    paid_at: Mapped[str | None] = mapped_column(String(100), nullable=True)
    matched_payment_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    result: Mapped[str | None] = mapped_column(String(40), nullable=True)

    file: Mapped[SettlementFile] = relationship(back_populates="records")

    @property
    def line_number(self) -> int:
        return self.row_number

    @line_number.setter
    def line_number(self, value: int) -> None:
        self.row_number = value


class ReconciliationReport(Base):
    """The generated nightly comparison for one settlement file."""

    __tablename__ = "reconciliation_reports"
    __table_args__ = (
        Index("ix_reconciliation_reports_biller_date", "biller_code", "settlement_date"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    file_id: Mapped[UUID] = mapped_column(ForeignKey("reconciliation_files.id"))
    biller_code: Mapped[str] = mapped_column(String(100))
    settlement_date: Mapped[date] = mapped_column(Date)
    source_file_name: Mapped[str] = mapped_column(String(255))
    generated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), server_default=func.now()
    )

    file: Mapped[SettlementFile] = relationship(back_populates="report")
    differences: Mapped[list[ReconciliationDifference]] = relationship(
        back_populates="report", cascade="all, delete-orphan"
    )


class ReconciliationDifference(Base):
    """One flagged discrepancy awaiting support review (the payment is never auto-fixed)."""

    __tablename__ = "reconciliation_differences"
    __table_args__ = (
        Index("ix_reconciliation_differences_report", "report_id"),
        Index("ix_reconciliation_differences_reference", "paylink_reference"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    report_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("reconciliation_reports.id", ondelete="CASCADE")
    )
    # Stored under the class-diagram column name "type" while the Python attribute
    # mirrors compare.Discrepancy.kind.
    kind: Mapped[DifferenceType] = mapped_column(
        "type",
        _enum(DifferenceType, 40, "reconciliation_difference_type"),
        default=DifferenceType.STATUS_MISMATCH,
    )
    paylink_reference: Mapped[str] = mapped_column(String(200))
    biller_reference: Mapped[str | None] = mapped_column(String(200), nullable=True)
    our_status: Mapped[str | None] = mapped_column(String(30), nullable=True)
    biller_status: Mapped[str | None] = mapped_column(String(30), nullable=True)
    our_amount: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    settlement_amount: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    detail: Mapped[str] = mapped_column(String(500))
    status: Mapped[DifferenceStatus] = mapped_column(
        _enum(DifferenceStatus, 20, "reconciliation_difference_status"),
        default=DifferenceStatus.OPEN,
    )
    review_note: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reviewed_by: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)

    report: Mapped[ReconciliationReport] = relationship(back_populates="differences")

    type = synonym("kind")

    @property
    def biller_amount(self) -> Decimal | None:
        return self.settlement_amount

    @biller_amount.setter
    def biller_amount(self, value: Decimal | None) -> None:
        self.settlement_amount = value

    @property
    def payment_reference(self) -> str:
        return self.paylink_reference

    @payment_reference.setter
    def payment_reference(self, value: str) -> None:
        self.paylink_reference = value


# Names used in the ER diagram.
ReconciliationFile = SettlementFile
ReconciliationItem = SettlementRecord
