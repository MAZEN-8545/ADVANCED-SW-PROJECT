"""Reconciliation parser and comparison tests (hard case 7)."""

from decimal import Decimal

import pytest

from app.reconciliation.compare import DiscrepancyKind, PaymentRecord, compare
from app.reconciliation.parser import SettlementFormatError, parse_settlement_csv

HEADER = "biller_reference,paylink_reference,amount,status,paid_at"


def _csv(*rows: str) -> str:
    return "\n".join([HEADER, *rows]) + "\n"


def _payment(ref: str, status: str, amount: str = "100.00") -> PaymentRecord:
    return PaymentRecord(paylink_reference=ref, status=status, amount=Decimal(amount))


class TestCompare:
    def test_matching_records_produce_no_discrepancies(self):
        rows = parse_settlement_csv(_csv("B-1,PL-1,100.00,SUCCESS,2026-01-01T00:00:00Z"))
        assert compare([_payment("PL-1", "Completed")], rows) == []

    def test_completed_payment_reported_failed_by_biller(self):
        rows = parse_settlement_csv(_csv("B-1,PL-1,100.00,FAILED,"))
        [item] = compare([_payment("PL-1", "Completed")], rows)
        assert item.kind is DiscrepancyKind.STATUS_MISMATCH
        assert (item.our_status, item.biller_status) == ("Completed", "FAILED")

    def test_failed_payment_reported_success_is_flagged(self):
        rows = parse_settlement_csv(_csv("B-1,PL-1,100.00,SUCCESS,2026-01-01T00:00:00Z"))
        [item] = compare([_payment("PL-1", "Failed")], rows)
        assert item.kind is DiscrepancyKind.STATUS_MISMATCH
        assert (item.our_status, item.biller_status) == ("Failed", "SUCCESS")

    def test_unknown_payment_needs_manual_resolution(self):
        rows = parse_settlement_csv(_csv("B-1,PL-1,100.00,SUCCESS,2026-01-01T00:00:00Z"))
        [item] = compare([_payment("PL-1", "Unknown")], rows)
        assert item.kind is DiscrepancyKind.STATUS_MISMATCH
        assert "manual resolution" in item.detail

    def test_completed_payment_missing_at_biller(self):
        [item] = compare([_payment("PL-1", "Completed")], [])
        assert item.kind is DiscrepancyKind.MISSING_AT_BILLER
        assert item.biller_status is None
        assert item.biller_amount is None

    def test_failed_payment_absent_from_file_is_not_a_discrepancy(self):
        assert compare([_payment("PL-1", "Failed")], []) == []

    def test_reference_unknown_to_paylink(self):
        rows = parse_settlement_csv(_csv("B-1,PL-9,100.00,SUCCESS,2026-01-01T00:00:00Z"))
        [item] = compare([], rows)
        assert item.kind is DiscrepancyKind.MISSING_IN_PAYLINK
        assert item.our_status is None
        assert item.our_amount is None

    def test_amount_difference(self):
        rows = parse_settlement_csv(_csv("B-1,PL-1,99.99,SUCCESS,2026-01-01T00:00:00Z"))
        [item] = compare([_payment("PL-1", "Completed")], rows)
        assert item.kind is DiscrepancyKind.AMOUNT_MISMATCH
        assert (item.our_amount, item.biller_amount) == (Decimal("100.00"), Decimal("99.99"))

    def test_duplicate_reference_compares_first_row_only(self):
        rows = parse_settlement_csv(
            _csv(
                "B-1,PL-1,100.00,SUCCESS,2026-01-01T00:00:00Z",
                "B-2,PL-1,100.00,FAILED,",
            )
        )
        [item] = compare([_payment("PL-1", "Completed")], rows)
        assert item.kind is DiscrepancyKind.DUPLICATE_IN_FILE
        assert "2 times" in item.detail

    def test_results_are_sorted_and_inputs_are_not_mutated(self):
        rows = parse_settlement_csv(
            _csv(
                "B-2,PL-2,90.00,FAILED,",
                "B-1,PL-1,90.00,FAILED,",
            )
        )
        payments = [_payment("PL-2", "Completed"), _payment("PL-1", "Completed")]
        rows_before, payments_before = list(rows), list(payments)
        result = compare(payments, rows)
        assert [(item.paylink_reference, item.kind) for item in result] == [
            ("PL-1", DiscrepancyKind.AMOUNT_MISMATCH),
            ("PL-1", DiscrepancyKind.STATUS_MISMATCH),
            ("PL-2", DiscrepancyKind.AMOUNT_MISMATCH),
            ("PL-2", DiscrepancyKind.STATUS_MISMATCH),
        ]
        assert rows == rows_before
        assert payments == payments_before


class TestParser:
    def test_accepts_failed_row_with_empty_optional_fields(self):
        [row] = parse_settlement_csv(_csv(",PL-1,10.00,FAILED,"))
        assert row.biller_reference == ""
        assert row.paid_at == ""
        assert row.amount == Decimal("10.00")
        assert row.status == "FAILED"

    @pytest.mark.parametrize(
        ("text", "line_number"),
        [
            pytest.param(
                "paylink_reference,biller_reference,amount,status,paid_at\n",
                1,
                id="wrong header",
            ),
            pytest.param(_csv("B-1,PL-1,10.0,SUCCESS,"), 2, id="one decimal amount"),
            pytest.param(_csv("B-1,PL-1,10.00,OK,"), 2, id="invalid status"),
            pytest.param(_csv("B-1,,10.00,SUCCESS,"), 2, id="empty reference"),
            pytest.param("", 1, id="empty text"),
        ],
    )
    def test_rejects_contract_violations(self, text, line_number):
        with pytest.raises(SettlementFormatError) as error:
            parse_settlement_csv(text)
        assert error.value.line_number == line_number
