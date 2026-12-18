"""Shared settlement CSV helpers for the mock billers (US-31 contract)."""

from __future__ import annotations

import csv
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from io import StringIO

SETTLEMENT_COLUMNS = (
    "biller_reference",
    "paylink_reference",
    "amount",
    "status",
    "paid_at",
)


@dataclass(frozen=True)
class SettlementRecord:
    """One recorded mock payment result written to the nightly CSV."""

    biller_reference: str
    paylink_reference: str
    amount: str
    status: str
    paid_at: str


def parse_settlement_mismatch(value: object) -> dict[str, str] | None:
    """Validate the common ``settlement_mismatch`` control value."""
    if not isinstance(value, Mapping):
        return None
    reference = value.get("paylink_reference")
    status = value.get("status")
    if not isinstance(reference, str) or not reference.strip():
        return None
    if status not in ("SUCCESS", "FAILED"):
        return None
    return {"paylink_reference": reference, "status": status}


def render_settlement_csv(
    records: Iterable[SettlementRecord],
    mismatch: Mapping[str, str] | None = None,
) -> str:
    """Render the strict common settlement CSV, optionally overriding one status."""
    mismatch_reference = mismatch.get("paylink_reference") if mismatch else None
    mismatch_status = mismatch.get("status") if mismatch else None
    output = StringIO()
    writer = csv.DictWriter(output, fieldnames=SETTLEMENT_COLUMNS, lineterminator="\n")
    writer.writeheader()
    for record in records:
        writer.writerow(
            {
                "biller_reference": record.biller_reference,
                "paylink_reference": record.paylink_reference,
                "amount": record.amount,
                "status": (
                    mismatch_status
                    if record.paylink_reference == mismatch_reference
                    else record.status
                ),
                "paid_at": record.paid_at,
            }
        )
    return output.getvalue()
