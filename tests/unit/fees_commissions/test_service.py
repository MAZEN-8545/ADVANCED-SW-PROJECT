"""FeeService quote behaviour (Slice E, US-19/20/21/22).

The service is the ``FeesPort`` adapter: it selects a fee strategy, applies the
promotion, prices the agent commission, and returns one ``PaymentFee`` snapshot.
Settlement posting is covered in ``test_settlement.py``.
"""

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from app.fees_commissions.commission import CommissionPolicy
from app.fees_commissions.config import FeesRules
from app.fees_commissions.promotion import PromotionWindow
from app.fees_commissions.service import FeeService
from app.fees_commissions.strategies import FixedFee, PercentageFee, Tier, TieredFee
from app.payment_processing.contracts import PayableService, PaymentFee, Principal

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
SESSION = object()
AGENT = Principal(account_id=uuid4(), role="agent")
CUSTOMER = Principal(account_id=uuid4(), role="customer")
SUPPORT = Principal(account_id=uuid4(), role="support")


def _internet() -> TieredFee:
    return TieredFee(
        (
            Tier(up_to=Decimal("200.00"), fee=Decimal("2.00")),
            Tier(up_to=None, fee=Decimal("4.00")),
        )
    )


def _rules() -> dict:
    return {
        "electricity": FixedFee(Decimal("2.50")),
        "water": FixedFee(Decimal("2.50")),
        "mobile_topup": PercentageFee(Decimal("0.015"), Decimal("1.00")),
        "internet": _internet(),
    }


def _service(
    *,
    rules: dict | None = None,
    promotion: PromotionWindow | None = None,
    now: datetime = NOW,
) -> FeeService:
    return FeeService(
        rules if rules is not None else _rules(),
        promotion,
        CommissionPolicy(Decimal("0.40")),
        clock=lambda: now,
    )


def _payable(service_id: str, biller_code: str = "ELECTROCO") -> PayableService:
    return PayableService(
        service_id=service_id,
        biller_code=biller_code,
        customer_identifier="meter-123",
    )


def _promotion() -> PromotionWindow:
    return PromotionWindow(
        biller_code="ELECTROCO",
        start_date=date(2026, 12, 13),
        end_date=date(2026, 12, 15),
    )


class TestFeeSelection:
    @pytest.mark.parametrize("service_id", ["electricity", "water"])
    def test_fixed_fee_charges_2_50(self, service_id):
        quote = _service().quote(SESSION, _payable(service_id), Decimal("350.00"), CUSTOMER)

        assert quote == PaymentFee(Decimal("2.50"), Decimal("0.00"))

    def test_percentage_fee_applies_to_the_amount(self):
        quote = _service().quote(
            SESSION, _payable("mobile_topup", "TOPUPNET"), Decimal("100.00"), CUSTOMER
        )

        assert quote.fee == Decimal("1.50")

    def test_percentage_fee_never_drops_below_the_minimum(self):
        quote = _service().quote(
            SESSION, _payable("mobile_topup", "TOPUPNET"), Decimal("10.00"), CUSTOMER
        )

        assert quote.fee == Decimal("1.00")

    def test_tiered_fee_is_inclusive_at_the_200_boundary(self):
        quote = _service().quote(
            SESSION, _payable("internet", "NETCO"), Decimal("200.00"), CUSTOMER
        )

        assert quote.fee == Decimal("2.00")

    def test_tiered_fee_is_4_00_above_the_boundary(self):
        quote = _service().quote(
            SESSION, _payable("internet", "NETCO"), Decimal("200.01"), CUSTOMER
        )

        assert quote.fee == Decimal("4.00")

    def test_invalid_amount_is_rejected_by_the_strategy(self):
        with pytest.raises(ValueError):
            _service().quote(SESSION, _payable("electricity"), Decimal("0.00"), CUSTOMER)


class TestRuleLookup:
    def test_exact_service_id_wins_over_a_biller_rule(self):
        rules = {
            "electricity": FixedFee(Decimal("2.50")),
            "ELECTROCO": FixedFee(Decimal("9.99")),
        }

        quote = _service(rules=rules).quote(
            SESSION, _payable("electricity", "ELECTROCO"), Decimal("100.00"), CUSTOMER
        )

        assert quote.fee == Decimal("2.50")

    def test_biller_fallback_is_case_insensitive(self):
        rules = {"ELECTROCO": FixedFee(Decimal("9.99"))}

        quote = _service(rules=rules).quote(
            SESSION, _payable("unknown_service", "electroco"), Decimal("100.00"), CUSTOMER
        )

        assert quote.fee == Decimal("9.99")

    def test_unknown_service_and_biller_raises(self):
        with pytest.raises(ValueError, match="no fee rule"):
            _service(rules={}).quote(
                SESSION, _payable("unknown_service", "UNKNOWN"), Decimal("100.00"), CUSTOMER
            )


class TestCommission:
    def test_agent_earns_40_percent_of_the_charged_fee(self):
        quote = _service().quote(SESSION, _payable("electricity"), Decimal("350.00"), AGENT)

        assert quote == PaymentFee(Decimal("2.50"), Decimal("1.00"))

    def test_customer_earns_no_commission(self):
        quote = _service().quote(SESSION, _payable("electricity"), Decimal("350.00"), CUSTOMER)

        assert quote.commission == Decimal("0.00")

    def test_support_earns_no_commission(self):
        quote = _service().quote(SESSION, _payable("electricity"), Decimal("350.00"), SUPPORT)

        assert quote.commission == Decimal("0.00")


class TestPromotion:
    def test_active_promotion_zeroes_the_fee_and_the_commission(self):
        quote = _service(promotion=_promotion()).quote(
            SESSION, _payable("electricity", "ELECTROCO"), Decimal("350.00"), AGENT
        )

        assert quote == PaymentFee(Decimal("0.00"), Decimal("0.00"))

    def test_promotion_does_not_affect_another_biller(self):
        rules = {"AQUACO": FixedFee(Decimal("2.50"))}

        quote = _service(rules=rules, promotion=_promotion()).quote(
            SESSION, _payable("water", "AQUACO"), Decimal("100.00"), AGENT
        )

        assert quote == PaymentFee(Decimal("2.50"), Decimal("1.00"))

    def test_expired_promotion_restores_the_normal_fee(self):
        after = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)

        quote = _service(promotion=_promotion(), now=after).quote(
            SESSION, _payable("electricity", "ELECTROCO"), Decimal("350.00"), AGENT
        )

        assert quote == PaymentFee(Decimal("2.50"), Decimal("1.00"))

    def test_no_promotion_configured_charges_the_normal_fee(self):
        quote = _service(promotion=None).quote(
            SESSION, _payable("electricity", "ELECTROCO"), Decimal("350.00"), AGENT
        )

        assert quote == PaymentFee(Decimal("2.50"), Decimal("1.00"))

    def test_promotion_uses_the_cairo_calendar(self):
        # 2026-12-15 22:30 UTC is already 2026-12-16 00:30 in Cairo: outside.
        at = datetime(2026, 12, 15, 22, 30, tzinfo=UTC)

        quote = _service(promotion=_promotion(), now=at).quote(
            SESSION, _payable("electricity", "ELECTROCO"), Decimal("350.00"), AGENT
        )

        assert quote.fee == Decimal("2.50")


class TestSettlementRequiresALedger:
    def test_settle_without_a_ledger_is_rejected(self):
        with pytest.raises(RuntimeError, match="ledger"):
            _service().settle(
                SESSION, uuid4(), uuid4(), PaymentFee(Decimal("2.50"), Decimal("1.00"))
            )

    def test_reverse_without_a_ledger_is_rejected(self):
        with pytest.raises(RuntimeError, match="ledger"):
            _service().reverse(
                SESSION,
                uuid4(),
                uuid4(),
                PaymentFee(Decimal("2.50"), Decimal("1.00")),
                uuid4(),
            )


class TestFromRules:
    def test_builds_a_working_service_from_the_yaml_config(self):
        service = FeeService.from_rules(FeesRules.load(), clock=lambda: NOW)

        quote = service.quote(SESSION, _payable("electricity"), Decimal("350.00"), AGENT)

        assert quote == PaymentFee(Decimal("2.50"), Decimal("1.00"))
