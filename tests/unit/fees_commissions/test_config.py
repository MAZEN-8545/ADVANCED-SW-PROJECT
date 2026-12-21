"""Fee and commission configuration loading (Slice E, FR-24 interim YAML).

The loader reads the existing ``config/business_rules.yaml`` without changing
it. Every monetary value must arrive as ``Decimal``; YAML strings are parsed
directly by pydantic, never through ``float``.
"""

from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.fees_commissions.config import MAX_BILL_AMOUNT, CommissionRule, FeesRules, PercentageRule
from app.fees_commissions.strategies import FixedFee, PercentageFee, TieredFee
from app.payment_processing.service import MAX_MONEY


def _load_yaml(tmp_path: Path, text: str) -> FeesRules:
    """Write a miniature rules file and load it through the public loader."""
    path = tmp_path / "business_rules.yaml"
    path.write_text(text, encoding="utf-8")
    return FeesRules.load(path)


def _percentage_rules(rate: Decimal) -> FeesRules:
    return FeesRules(
        fees={
            "mobile_topup": PercentageRule(
                type="percentage",
                rate=rate,
                minimum=Decimal("1.00"),
            )
        },
        commission=CommissionRule(agent_share_of_fee=Decimal("0.40")),
    )


class TestDefaultConfiguration:
    def test_loads_category_and_demo_catalog_fee_rules(self):
        strategies = FeesRules.load().strategies()

        assert set(strategies) == {
            "electricity",
            "water",
            "mobile_topup",
            "internet",
            "electroco-prepaid",
            "aquaco-water",
            "topupnet-mobile",
        }
        assert isinstance(strategies["electricity"], FixedFee)
        assert strategies["electricity"].calculate(Decimal("350.00")) == Decimal("2.50")
        assert isinstance(strategies["water"], FixedFee)
        assert strategies["water"].calculate(Decimal("350.00")) == Decimal("2.50")
        assert isinstance(strategies["mobile_topup"], PercentageFee)
        assert strategies["mobile_topup"].calculate(Decimal("100.00")) == Decimal("1.50")
        assert strategies["mobile_topup"].calculate(Decimal("10.00")) == Decimal("1.00")
        assert isinstance(strategies["internet"], TieredFee)
        assert strategies["internet"].calculate(Decimal("200.00")) == Decimal("2.00")
        assert strategies["internet"].calculate(Decimal("200.01")) == Decimal("4.00")
        assert strategies["electroco-prepaid"].calculate(Decimal("350.00")) == Decimal("2.50")
        assert strategies["aquaco-water"].calculate(Decimal("350.00")) == Decimal("2.50")
        assert strategies["topupnet-mobile"].calculate(Decimal("100.00")) == Decimal("1.50")
        assert strategies["topupnet-mobile"].calculate(Decimal("10.00")) == Decimal("1.00")

    def test_reads_the_commission_rate(self):
        assert FeesRules.load().commission_policy().rate == Decimal("0.40")

    def test_null_promotion_builds_no_window(self):
        assert FeesRules.load().promotion_window() is None

    def test_monetary_values_are_decimal_not_float(self):
        rules = FeesRules.load()
        strategies = rules.strategies()

        assert isinstance(strategies["electricity"].amount, Decimal)
        assert isinstance(strategies["mobile_topup"].rate, Decimal)
        assert isinstance(strategies["mobile_topup"].minimum, Decimal)
        assert isinstance(rules.commission.agent_share_of_fee, Decimal)


class TestValidation:
    def test_partial_promotion_is_rejected(self, tmp_path):
        rules = _load_yaml(
            tmp_path,
            """
fees:
  electricity: {type: fixed, amount: "2.50"}
promotion:
  biller: electroco
  start_date: null
  end_date: null
commission:
  agent_share_of_fee: "0.40"
""",
        )
        with pytest.raises(ValueError):
            rules.promotion_window()

    def test_inverted_promotion_dates_are_rejected(self, tmp_path):
        rules = _load_yaml(
            tmp_path,
            """
fees:
  electricity: {type: fixed, amount: "2.50"}
promotion:
  biller: electroco
  start_date: 2026-12-15
  end_date: 2026-12-13
commission:
  agent_share_of_fee: "0.40"
""",
        )
        with pytest.raises(ValueError):
            rules.promotion_window()

    def test_unknown_fee_type_is_rejected(self, tmp_path):
        with pytest.raises(ValidationError):
            _load_yaml(
                tmp_path,
                """
fees:
  electricity: {type: mystery, amount: "2.50"}
promotion: {biller: null, start_date: null, end_date: null}
commission: {agent_share_of_fee: "0.40"}
""",
            )

    def test_non_half_up_rounding_is_rejected(self, tmp_path):
        with pytest.raises(ValidationError):
            _load_yaml(
                tmp_path,
                """
fees:
  mobile_topup:
    type: percentage
    rate: "0.015"
    minimum: "1.00"
    rounding: ROUND_HALF_EVEN
promotion: {biller: null, start_date: null, end_date: null}
commission: {agent_share_of_fee: "0.40"}
""",
            )

    def test_tiered_fee_requires_an_open_ended_last_band(self, tmp_path):
        with pytest.raises(ValidationError):
            _load_yaml(
                tmp_path,
                """
fees:
  internet:
    type: tiered
    tiers:
      - { up_to: "200.00", fee: "2.00" }
promotion: {biller: null, start_date: null, end_date: null}
commission: {agent_share_of_fee: "0.40"}
""",
            )

    def test_zero_valued_up_to_is_rejected(self, tmp_path):
        with pytest.raises(ValidationError):
            _load_yaml(
                tmp_path,
                """
fees:
  internet:
    type: tiered
    tiers:
      - { up_to: "0.00", fee: "1.00" }
      - { above: "0.00", fee: "4.00" }
promotion: {biller: null, start_date: null, end_date: null}
commission: {agent_share_of_fee: "0.40"}
""",
            )


class TestPercentageRateRepresentability:
    def test_max_bill_amount_matches_payment_processing(self):
        assert MAX_BILL_AMOUNT == MAX_MONEY

    def test_high_but_representable_rate_is_accepted_at_the_maximum_amount(self):
        strategies = _percentage_rules(Decimal("1000000")).strategies()

        assert strategies["mobile_topup"].calculate(MAX_BILL_AMOUNT) == Decimal(
            "999999999999990000.00"
        )

    def test_rate_beyond_the_representable_range_is_rejected(self):
        with pytest.raises(ValueError, match="represented"):
            _percentage_rules(Decimal("1E+20")).strategies()
