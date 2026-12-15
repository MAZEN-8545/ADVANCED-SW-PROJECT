"""Settlement and reversal posting for fee income and agent commission (Slice G).

``FeesPort.settle`` runs inside the caller's completion transaction after the
payer wallet is locked and captured. ``FeesPort.reverse`` runs inside the
approved-refund transaction. These tests pin the posting amounts and order.
"""

from decimal import Decimal
from uuid import uuid4

import pytest

from app.fees_commissions.commission import CommissionPolicy
from app.fees_commissions.service import FeeService
from app.payment_processing.contracts import PaymentFee

AGENT = uuid4()
REFERENCE = uuid4()
APPROVER = uuid4()


class RecordingLedger:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def post_fee_income(self, session, reference, amount):
        self.calls.append(("fee_income", reference, amount))

    def pay_commission(self, session, agent, reference, amount):
        self.calls.append(("commission", agent, reference, amount))

    def reverse_fee_income(self, session, reference, amount):
        self.calls.append(("fee_income_reversal", reference, amount))

    def reverse_commission(self, session, agent, reference, amount):
        self.calls.append(("commission_reversal", agent, reference, amount))


def _service(ledger: RecordingLedger | None = None) -> FeeService:
    return FeeService(
        {},
        None,
        CommissionPolicy(Decimal("0.40")),
        ledger=ledger,
    )


class TestSettlement:
    def test_agent_completion_posts_the_gross_fee_then_the_commission(self):
        ledger = RecordingLedger()

        _service(ledger).settle(
            object(),
            AGENT,
            REFERENCE,
            PaymentFee(Decimal("2.50"), Decimal("1.00")),
        )

        assert ledger.calls == [
            ("fee_income", REFERENCE, Decimal("2.50")),
            ("commission", AGENT, REFERENCE, Decimal("1.00")),
        ]

    def test_customer_completion_posts_fee_income_only(self):
        ledger = RecordingLedger()

        _service(ledger).settle(
            object(),
            uuid4(),
            REFERENCE,
            PaymentFee(Decimal("2.50"), Decimal("0.00")),
        )

        assert ledger.calls == [("fee_income", REFERENCE, Decimal("2.50"))]

    def test_zero_fee_and_zero_commission_post_nothing(self):
        ledger = RecordingLedger()

        _service(ledger).settle(
            object(),
            AGENT,
            REFERENCE,
            PaymentFee(Decimal("0.00"), Decimal("0.00")),
        )

        assert ledger.calls == []

    def test_commission_above_the_fee_is_rejected(self):
        ledger = RecordingLedger()

        with pytest.raises(ValueError, match="commission"):
            _service(ledger).settle(
                object(),
                AGENT,
                REFERENCE,
                PaymentFee(Decimal("2.50"), Decimal("2.51")),
            )

        assert ledger.calls == []

    def test_amount_with_more_than_two_decimal_places_is_rejected(self):
        ledger = RecordingLedger()

        with pytest.raises(ValueError, match="decimal places"):
            _service(ledger).settle(
                object(),
                AGENT,
                REFERENCE,
                PaymentFee(Decimal("2.505"), Decimal("1.00")),
            )

        assert ledger.calls == []

    def test_non_decimal_amount_is_rejected(self):
        ledger = RecordingLedger()

        with pytest.raises(TypeError, match="Decimal"):
            _service(ledger).settle(
                object(),
                AGENT,
                REFERENCE,
                PaymentFee(2.5, 1.0),  # type: ignore[arg-type]
            )

        assert ledger.calls == []

    def test_negative_fee_is_rejected(self):
        ledger = RecordingLedger()

        with pytest.raises(ValueError, match="negative"):
            _service(ledger).settle(
                object(),
                AGENT,
                REFERENCE,
                PaymentFee(Decimal("-1.00"), Decimal("0.00")),
            )

        assert ledger.calls == []

    def test_non_finite_fee_is_rejected(self):
        ledger = RecordingLedger()

        with pytest.raises(ValueError, match="finite"):
            _service(ledger).settle(
                object(),
                AGENT,
                REFERENCE,
                PaymentFee(Decimal("NaN"), Decimal("0.00")),
            )

        assert ledger.calls == []

    def test_unrepresentably_large_fee_is_rejected(self):
        ledger = RecordingLedger()

        with pytest.raises(ValueError, match="decimal places"):
            _service(ledger).settle(
                object(),
                AGENT,
                REFERENCE,
                PaymentFee(Decimal("1E+100"), Decimal("0.00")),
            )

        assert ledger.calls == []

    def test_settlement_requires_a_configured_ledger(self):
        with pytest.raises(RuntimeError, match="ledger"):
            _service().settle(
                object(),
                AGENT,
                REFERENCE,
                PaymentFee(Decimal("2.50"), Decimal("1.00")),
            )


class TestReversal:
    def test_reversal_reverses_the_commission_before_the_fee(self):
        ledger = RecordingLedger()

        _service(ledger).reverse(
            object(),
            AGENT,
            REFERENCE,
            PaymentFee(Decimal("2.50"), Decimal("1.00")),
            APPROVER,
        )

        assert ledger.calls == [
            ("commission_reversal", AGENT, REFERENCE, Decimal("1.00")),
            ("fee_income_reversal", REFERENCE, Decimal("2.50")),
        ]

    def test_reversal_without_commission_reverses_fee_income_only(self):
        ledger = RecordingLedger()

        _service(ledger).reverse(
            object(),
            uuid4(),
            REFERENCE,
            PaymentFee(Decimal("2.50"), Decimal("0.00")),
            APPROVER,
        )

        assert ledger.calls == [("fee_income_reversal", REFERENCE, Decimal("2.50"))]

    def test_zero_fee_reversal_posts_nothing(self):
        ledger = RecordingLedger()

        _service(ledger).reverse(
            object(),
            AGENT,
            REFERENCE,
            PaymentFee(Decimal("0.00"), Decimal("0.00")),
            APPROVER,
        )

        assert ledger.calls == []

    def test_reversal_requires_a_configured_ledger(self):
        with pytest.raises(RuntimeError, match="ledger"):
            _service().reverse(
                object(),
                AGENT,
                REFERENCE,
                PaymentFee(Decimal("2.50"), Decimal("1.00")),
                APPROVER,
            )
