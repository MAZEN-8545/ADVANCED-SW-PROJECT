"""Detect and report differences between PayLink and a biller settlement file."""

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from .parser import SettlementRow

_EXPECTED = {"Completed": "SUCCESS", "Failed": "FAILED", "Refunded": "FAILED"}
_MANUAL = {"Unknown", "SentToBiller"}


class DiscrepancyKind(StrEnum):
    """Kind of difference found during reconciliation."""

    STATUS_MISMATCH = "STATUS_MISMATCH"
    AMOUNT_MISMATCH = "AMOUNT_MISMATCH"
    MISSING_AT_BILLER = "MISSING_AT_BILLER"
    MISSING_IN_PAYLINK = "MISSING_IN_PAYLINK"
    DUPLICATE_IN_FILE = "DUPLICATE_IN_FILE"
    REFERENCE_MISMATCH = "REFERENCE_MISMATCH"


@dataclass(frozen=True)
class PaymentRecord:
    """PayLink's own record of one payment."""

    paylink_reference: str
    status: str
    amount: Decimal


@dataclass(frozen=True)
class Discrepancy:
    """One reported difference; nothing is changed automatically."""

    paylink_reference: str
    kind: DiscrepancyKind
    our_status: str | None
    biller_status: str | None
    our_amount: Decimal | None
    biller_amount: Decimal | None
    detail: str


def compare(payments: list[PaymentRecord], rows: list[SettlementRow]) -> list[Discrepancy]:
    """Compare both sides, sorted by reference then kind."""
    ours = {payment.paylink_reference: payment for payment in payments}
    first: dict[str, SettlementRow] = {}
    repeats: dict[str, int] = {}
    for row in rows:
        ref = row.paylink_reference
        repeats[ref] = repeats.get(ref, 0) + 1
        first.setdefault(ref, row)
    found = [
        _diff(
            ours.get(ref),
            first[ref],
            DiscrepancyKind.DUPLICATE_IN_FILE,
            f"reference appears {count} times; first occurrence compared",
        )
        for ref, count in repeats.items()
        if count > 1
    ]
    for ref, row in first.items():
        if (payment := ours.get(ref)) is None:
            found.append(
                _diff(
                    None, row, DiscrepancyKind.MISSING_IN_PAYLINK, "reference is unknown to PayLink"
                )
            )
        else:
            found.extend(_compare_row(payment, row))
    for ref, payment in ours.items():
        if ref not in first and payment.status == "Completed":
            found.append(
                _diff(
                    payment,
                    None,
                    DiscrepancyKind.MISSING_AT_BILLER,
                    "Completed payment is absent from the settlement file",
                )
            )
    return sorted(found, key=lambda item: (item.paylink_reference, item.kind.value))


def _compare_row(payment: PaymentRecord, row: SettlementRow) -> list[Discrepancy]:
    """Compare one payment with its settlement row."""
    if payment.status in _MANUAL:
        return [
            _diff(
                payment,
                row,
                DiscrepancyKind.STATUS_MISMATCH,
                f"{payment.status} row needs manual resolution",
            )
        ]
    expected = _EXPECTED.get(payment.status)
    found = []
    if expected is not None and row.status != expected:
        found.append(
            _diff(
                payment,
                row,
                DiscrepancyKind.STATUS_MISMATCH,
                f"expected {expected} in the file, found {row.status}",
            )
        )
    if expected is not None and payment.amount != row.amount:
        found.append(
            _diff(
                payment,
                row,
                DiscrepancyKind.AMOUNT_MISMATCH,
                f"PayLink {payment.amount} differs from biller {row.amount}",
            )
        )
    return found


def _diff(
    payment: PaymentRecord | None, row: SettlementRow | None, kind: DiscrepancyKind, detail: str
) -> Discrepancy:
    """Build one discrepancy from whichever sides exist."""
    ref = (payment or row).paylink_reference
    ours = (payment.status, payment.amount) if payment else (None, None)
    theirs = (row.status, row.amount) if row else (None, None)
    return Discrepancy(ref, kind, ours[0], theirs[0], ours[1], theirs[1], detail)
