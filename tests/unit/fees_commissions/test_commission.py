"""Agent commission behaviour (US-22, FR-17, decisions A7/A22).

The policy prices the commission snapshot. It does not decide *when* the
commission is paid: Payment Processing calls ``FeesPort.settle`` only after a
successful completion.
"""

from dataclasses import FrozenInstanceError
from decimal import Decimal

import pytest

from app.fees_commissions.commission import CommissionPolicy


def _policy(rate: str = "0.40") -> CommissionPolicy:
    return CommissionPolicy(Decimal(rate))


class TestCommissionAmount:
    def test_agent_earns_40_percent_of_the_service_fee(self):
        assert _policy().calculate(Decimal("2.50"), payer_role="agent") == Decimal("1.00")

    def test_rounds_down_when_the_third_decimal_is_below_five(self):
        # 2.51 * 0.40 = 1.004
        assert _policy().calculate(Decimal("2.51"), payer_role="agent") == Decimal("1.00")

    def test_rounds_up_when_the_third_decimal_is_five_or_more(self):
        # 2.52 * 0.40 = 1.008
        assert _policy().calculate(Decimal("2.52"), payer_role="agent") == Decimal("1.01")

    def test_zero_fee_pays_zero_commission(self):
        # Promotion: the charged fee is 0.00, so the base for commission is 0.00.
        assert _policy().calculate(Decimal("0.00"), payer_role="agent") == Decimal("0.00")

    def test_customer_earns_no_commission(self):
        assert _policy().calculate(Decimal("2.50"), payer_role="customer") == Decimal("0.00")

    def test_support_earns_no_commission(self):
        assert _policy().calculate(Decimal("2.50"), payer_role="support") == Decimal("0.00")

    def test_role_match_ignores_case_and_surrounding_spaces(self):
        assert _policy().calculate(Decimal("2.50"), payer_role=" Agent ") == Decimal("1.00")

    def test_a_sub_cent_commission_rounds_to_zero(self):
        # 0.01 * 0.40 = 0.004
        assert _policy().calculate(Decimal("0.01"), payer_role="agent") == Decimal("0.00")

    def test_half_up_rounding_is_applied(self):
        # 1.00 * 0.025 = 0.025 -> HALF_UP gives 0.03 (half-even would give 0.02).
        assert _policy("0.025").calculate(Decimal("1.00"), payer_role="agent") == Decimal("0.03")

    def test_zero_rate_pays_nothing(self):
        assert _policy("0.00").calculate(Decimal("2.50"), payer_role="agent") == Decimal("0.00")


class TestRateValidation:
    def test_rejects_a_float_rate(self):
        with pytest.raises(TypeError):
            CommissionPolicy(0.40)  # type: ignore[arg-type]

    @pytest.mark.parametrize("rate", ["-0.01", "NaN", "Infinity"])
    def test_rejects_an_invalid_rate(self, rate):
        with pytest.raises(ValueError):
            _policy(rate)

    def test_rejects_a_rate_above_one(self):
        with pytest.raises(ValueError):
            _policy("1.01")


class TestFeeValidation:
    def test_rejects_a_float_fee(self):
        with pytest.raises(TypeError):
            _policy().calculate(2.50, payer_role="agent")  # type: ignore[arg-type]

    @pytest.mark.parametrize("fee", ["-0.01", "2.505", "NaN", "Infinity"])
    def test_rejects_an_invalid_fee(self, fee):
        with pytest.raises(ValueError):
            _policy().calculate(Decimal(fee), payer_role="agent")

    def test_rejects_a_fee_too_large_to_quantise(self):
        # 1E+100 cannot be expressed in cents; it must become ValueError
        # rather than leaking decimal.InvalidOperation.
        with pytest.raises(ValueError):
            _policy().calculate(Decimal("1E+100"), payer_role="agent")


class TestRoleValidation:
    def test_rejects_a_non_string_role(self):
        with pytest.raises(TypeError):
            _policy().calculate(Decimal("2.50"), payer_role=None)  # type: ignore[arg-type]


class TestImmutability:
    def test_the_rate_cannot_be_changed(self):
        policy = _policy()
        with pytest.raises(FrozenInstanceError):
            policy.rate = Decimal("0.50")
