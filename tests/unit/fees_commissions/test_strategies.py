"""Fee strategy behaviour, before any service or database exists.

Open issues deferred to Slice F (deliberately not asserted here):

* a finite but absurd rate (e.g. ``Decimal("1E+100")``) reaches
  ``Decimal.quantize`` and raises ``decimal.InvalidOperation``, not ``ValueError``;
* ``Tier(up_to=Decimal("0.00"), ...)`` is accepted even though no positive
  amount can ever match that band.
"""

from dataclasses import FrozenInstanceError
from decimal import Decimal

import pytest

from app.fees_commissions.strategies import FixedFee, PercentageFee, Tier, TieredFee


def _two_band_tiered() -> TieredFee:
    """The internet rule reused by the cross-strategy tests."""
    return TieredFee(
        (
            Tier(up_to=Decimal("200.00"), fee=Decimal("2.00")),
            Tier(up_to=None, fee=Decimal("4.00")),
        )
    )


class TestFixedFee:
    def test_charges_the_configured_amount(self):
        assert FixedFee(Decimal("2.50")).calculate(Decimal("123.45")) == Decimal("2.50")

    def test_accepts_zero_for_a_free_rule(self):
        assert FixedFee(Decimal("0.00")).calculate(Decimal("10.00")) == Decimal("0.00")

    @pytest.mark.parametrize("amount", ["-0.01", "2.505", "NaN", "Infinity"])
    def test_rejects_invalid_configured_amount(self, amount):
        with pytest.raises(ValueError):
            FixedFee(Decimal(amount))

    def test_rejects_a_float_configured_amount(self):
        with pytest.raises(TypeError):
            FixedFee(2.50)  # type: ignore[arg-type]


class TestPercentageFee:
    @pytest.mark.parametrize(
        ("amount", "expected"),
        [
            ("100.00", "1.50"),
            # 0.30 is raised to the 1.00 minimum.
            ("20.00", "1.00"),
            # 0.49995 rounds to 0.50, still below the minimum.
            ("33.33", "1.00"),
            # 0.99990 rounds to 1.00, exactly the minimum.
            ("66.66", "1.00"),
            # 1.005 rounds HALF_UP to 1.01 (half-even would give 1.00).
            ("67.00", "1.01"),
            ("200.00", "3.00"),
            ("10000.00", "150.00"),
        ],
    )
    def test_rounds_half_up_then_applies_the_minimum(self, amount, expected):
        fee = PercentageFee(Decimal("0.015"), minimum=Decimal("1.00"))
        assert fee.calculate(Decimal(amount)) == Decimal(expected)

    @pytest.mark.parametrize("rate", ["-0.01", "NaN", "Infinity"])
    def test_rejects_invalid_rate(self, rate):
        with pytest.raises(ValueError):
            PercentageFee(Decimal(rate))

    def test_rejects_negative_minimum(self):
        with pytest.raises(ValueError):
            PercentageFee(Decimal("0.015"), minimum=Decimal("-0.01"))

    def test_rejects_a_float_rate(self):
        with pytest.raises(TypeError):
            PercentageFee(0.015)  # type: ignore[arg-type]

    def test_rejects_a_float_minimum(self):
        with pytest.raises(TypeError):
            PercentageFee(Decimal("0.015"), minimum=1.00)  # type: ignore[arg-type]

    @pytest.mark.parametrize("minimum", ["NaN", "Infinity"])
    def test_rejects_a_non_finite_minimum(self, minimum):
        with pytest.raises(ValueError):
            PercentageFee(Decimal("0.015"), minimum=Decimal(minimum))

    def test_rejects_a_minimum_with_more_than_two_decimals(self):
        with pytest.raises(ValueError):
            PercentageFee(Decimal("0.015"), minimum=Decimal("1.005"))

    def test_defaults_to_no_minimum(self):
        assert PercentageFee(Decimal("0.015")).calculate(Decimal("10.00")) == Decimal("0.15")

    def test_accepts_a_zero_rate(self):
        assert PercentageFee(Decimal("0.00")).calculate(Decimal("10.00")) == Decimal("0.00")


class TestTier:
    def test_rejects_a_float_up_to(self):
        with pytest.raises(TypeError):
            Tier(up_to=200.0, fee=Decimal("2.00"))  # type: ignore[arg-type]

    def test_rejects_a_float_fee(self):
        with pytest.raises(TypeError):
            Tier(up_to=Decimal("200.00"), fee=2.00)  # type: ignore[arg-type]

    @pytest.mark.parametrize("fee", ["-0.01", "1.005", "NaN", "Infinity"])
    def test_rejects_an_invalid_fee(self, fee):
        with pytest.raises(ValueError):
            Tier(up_to=Decimal("200.00"), fee=Decimal(fee))

    @pytest.mark.parametrize("up_to", ["-0.01", "200.005", "NaN", "Infinity"])
    def test_rejects_an_invalid_up_to(self, up_to):
        with pytest.raises(ValueError):
            Tier(up_to=Decimal(up_to), fee=Decimal("2.00"))


class TestTieredFee:
    @pytest.mark.parametrize(
        ("amount", "expected"),
        [
            ("5.00", "2.00"),
            ("200.00", "2.00"),
            ("200.01", "4.00"),
            ("10000.00", "4.00"),
        ],
    )
    def test_selects_the_band_inclusively(self, amount, expected):
        fee = TieredFee(
            (
                Tier(up_to=Decimal("200.00"), fee=Decimal("2.00")),
                Tier(up_to=None, fee=Decimal("4.00")),
            )
        )
        assert fee.calculate(Decimal(amount)) == Decimal(expected)

    def test_rejects_an_empty_tier_list(self):
        with pytest.raises(ValueError):
            TieredFee(())

    def test_requires_the_last_tier_to_be_open_ended(self):
        with pytest.raises(ValueError):
            TieredFee((Tier(up_to=Decimal("200.00"), fee=Decimal("2.00")),))

    def test_rejects_an_open_ended_tier_before_the_last(self):
        with pytest.raises(ValueError):
            TieredFee(
                (
                    Tier(up_to=None, fee=Decimal("2.00")),
                    Tier(up_to=Decimal("200.00"), fee=Decimal("4.00")),
                )
            )

    def test_rejects_duplicate_boundaries(self):
        with pytest.raises(ValueError):
            TieredFee(
                (
                    Tier(up_to=Decimal("200.00"), fee=Decimal("2.00")),
                    Tier(up_to=Decimal("200.00"), fee=Decimal("3.00")),
                    Tier(up_to=None, fee=Decimal("4.00")),
                )
            )

    def test_rejects_decreasing_boundaries(self):
        with pytest.raises(ValueError):
            TieredFee(
                (
                    Tier(up_to=Decimal("300.00"), fee=Decimal("2.00")),
                    Tier(up_to=Decimal("200.00"), fee=Decimal("3.00")),
                    Tier(up_to=None, fee=Decimal("4.00")),
                )
            )

    def test_rejects_a_non_tier_item(self):
        with pytest.raises(TypeError):
            TieredFee((object(),))  # type: ignore[arg-type]

    def test_accepts_a_list_and_normalises_it_to_a_tuple(self):
        fee = TieredFee(
            [  # type: ignore[arg-type]
                Tier(up_to=Decimal("200.00"), fee=Decimal("2.00")),
                Tier(up_to=None, fee=Decimal("4.00")),
            ]
        )
        assert isinstance(fee.tiers, tuple)
        assert fee.calculate(Decimal("300.00")) == Decimal("4.00")

    @pytest.mark.parametrize(
        ("amount", "expected"),
        [
            ("100.00", "1.00"),
            ("100.01", "2.00"),
            ("500.00", "2.00"),
            ("500.01", "3.00"),
        ],
    )
    def test_selects_the_middle_band_of_three(self, amount, expected):
        fee = TieredFee(
            (
                Tier(up_to=Decimal("100.00"), fee=Decimal("1.00")),
                Tier(up_to=Decimal("500.00"), fee=Decimal("2.00")),
                Tier(up_to=None, fee=Decimal("3.00")),
            )
        )
        assert fee.calculate(Decimal(amount)) == Decimal(expected)

    def test_allows_a_single_open_ended_tier(self):
        fee = TieredFee((Tier(up_to=None, fee=Decimal("3.00")),))
        assert fee.calculate(Decimal("5.00")) == Decimal("3.00")


class TestAmountValidation:
    def test_rejects_float_amounts(self):
        with pytest.raises(TypeError):
            FixedFee(Decimal("2.50")).calculate(1.5)  # type: ignore[arg-type]

    @pytest.mark.parametrize("amount", ["0", "-1.00", "NaN", "Infinity"])
    def test_rejects_invalid_payment_amounts(self, amount):
        with pytest.raises(ValueError):
            PercentageFee(Decimal("0.015")).calculate(Decimal(amount))

    @pytest.mark.parametrize(
        "strategy",
        [
            FixedFee(Decimal("2.50")),
            PercentageFee(Decimal("0.015")),
            _two_band_tiered(),
        ],
        ids=["fixed", "percentage", "tiered"],
    )
    @pytest.mark.parametrize("amount", ["12.345", "1E-10"])
    def test_rejects_non_cent_amounts_for_every_strategy(self, strategy, amount):
        with pytest.raises(ValueError):
            strategy.calculate(Decimal(amount))

    def test_rejects_an_amount_too_large_to_quantise(self):
        # 1E+100 cannot be expressed in cents; it must become ValueError
        # rather than leaking decimal.InvalidOperation out of quote().
        with pytest.raises(ValueError):
            FixedFee(Decimal("2.50")).calculate(Decimal("1E+100"))

    @pytest.mark.parametrize("amount", ["0", "-1.00", "NaN", "Infinity"])
    def test_tiered_fee_rejects_invalid_payment_amounts(self, amount):
        with pytest.raises(ValueError):
            _two_band_tiered().calculate(Decimal(amount))

    def test_tiered_fee_rejects_a_float_payment_amount(self):
        with pytest.raises(TypeError):
            _two_band_tiered().calculate(1.5)  # type: ignore[arg-type]


class TestImmutability:
    @pytest.mark.parametrize(
        ("strategy", "attribute", "value"),
        [
            (FixedFee(Decimal("2.50")), "amount", Decimal("3.00")),
            (PercentageFee(Decimal("0.015")), "rate", Decimal("0.02")),
            (_two_band_tiered(), "tiers", ()),
        ],
        ids=["fixed", "percentage", "tiered"],
    )
    def test_frozen_strategies_cannot_be_mutated(self, strategy, attribute, value):
        with pytest.raises(FrozenInstanceError):
            setattr(strategy, attribute, value)
