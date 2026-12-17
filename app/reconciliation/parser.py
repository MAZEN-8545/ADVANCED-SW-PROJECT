"""Strict parser for the nightly biller settlement CSV."""

import csv
import io
import re
from dataclasses import dataclass
from decimal import Decimal

COLUMNS = ("biller_reference", "paylink_reference", "amount", "status", "paid_at")
_AMOUNT = re.compile(r"\d+\.\d{2}")


class SettlementFormatError(ValueError):
    """Raised when a settlement line breaks the CSV contract."""

    def __init__(self, message: str, line_number: int) -> None:
        super().__init__(f"line {line_number}: {message}")
        self.line_number = line_number


@dataclass(frozen=True)
class SettlementRow:
    """One validated settlement line."""

    biller_reference: str
    paylink_reference: str
    amount: Decimal
    status: str
    paid_at: str


def parse_settlement_csv(text: str) -> list[SettlementRow]:
    """Parse settlement CSV text, raising SettlementFormatError on any violation."""
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames != list(COLUMNS):
        raise SettlementFormatError(f"header must be {','.join(COLUMNS)}", 1)
    parsed: list[SettlementRow] = []
    for raw in reader:
        line = reader.line_num
        if None in raw or any(value is None for value in raw.values()):
            raise SettlementFormatError("wrong number of columns", line)
        reference = raw["paylink_reference"]
        amount = raw["amount"]
        status = raw["status"]
        if not reference:
            raise SettlementFormatError("paylink_reference is required", line)
        if not _AMOUNT.fullmatch(amount):
            raise SettlementFormatError("amount needs exactly two decimals", line)
        if status not in ("SUCCESS", "FAILED"):
            raise SettlementFormatError("status must be SUCCESS or FAILED", line)
        parsed.append(
            SettlementRow(
                raw["biller_reference"], reference, Decimal(amount), status, raw["paid_at"]
            )
        )
    return parsed
