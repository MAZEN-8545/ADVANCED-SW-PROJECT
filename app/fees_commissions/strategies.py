"""Pure fee strategies (Strategy pattern).

Each rule answers one question: given a bill amount, how much fee is charged?
The classes here contain only ``Decimal`` maths: no FastAPI, no SQLAlchemy, no
``Session``. That keeps the business rules testable and reusable by any caller.

Money rules (NFR-7):
* every monetary value is a ``Decimal`` (never ``float``),
* values are finite, non-negative and quantised to two decimal places,
* rounding uses ``ROUND_HALF_UP`` (decision A19).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Protocol

CENT = Decimal("0.01")
ZERO = Decimal("0.00")


# FeeStrategy – The common interface
class FeeStrategy(Protocol):
    """A fee algorithm behind a single method."""

    def calculate(self, amount: Decimal) -> Decimal:
        """Return the fee charged for ``amount``."""
        ...


# Before calculating fees, the code checks that the input values are valid.
def _require_money(value: Decimal, label: str) -> Decimal:
    """Validate a monetary ``Decimal`` and return it unchanged."""
    if not isinstance(value, Decimal):
        raise TypeError(f"{label} must be a Decimal, not {type(value).__name__}")
    if not value.is_finite():
        raise ValueError(f"{label} must be finite")
    if value < ZERO:
        raise ValueError(f"{label} must not be negative")
    try:  # quantize() changes a Decimal to the requested decimal precision
        quantised = value.quantize(CENT)
    except InvalidOperation:
        raise ValueError(f"{label} must have at most 2 decimal places") from None
    if value != quantised:
        raise ValueError(f"{label} must have at most 2 decimal places")
    return value


def _require_amount(amount: Decimal) -> Decimal:
    """Validate a bill amount: money, but strictly greater than zero."""
    _require_money(amount, "amount")
    if amount <= ZERO:
        raise ValueError("amount must be greater than zero")
    return amount


def _require_rate(rate: Decimal) -> Decimal:
    """Validate a percentage rate; rates are not capped to two decimals."""
    if not isinstance(rate, Decimal):
        raise TypeError(f"rate must be a Decimal, not {type(rate).__name__}")
    if not rate.is_finite():
        raise ValueError("rate must be finite")
    if rate < ZERO:
        raise ValueError("rate must not be negative")
    return rate


# It makes the dataclass immutable.
@dataclass(frozen=True)
class FixedFee:
    """Charge the same fee for every payment (electricity / water: 2.50)."""

    amount: Decimal

    def __post_init__(self) -> None:
        _require_money(self.amount, "amount")

    def calculate(self, amount: Decimal) -> Decimal:
        _require_amount(amount)
        return self.amount


@dataclass(frozen=True)
class PercentageFee:
    """Charge ``rate`` of the amount, never less than ``minimum``.

    Mobile top-up, for example: 1.5 % with a 1.00 floor.
    """

    rate: Decimal
    minimum: Decimal = ZERO  # lowest fee allowed.

    def __post_init__(self) -> None:
        _require_rate(self.rate)
        _require_money(self.minimum, "minimum")

    def calculate(self, amount: Decimal) -> Decimal:
        amount = _require_amount(amount)
        fee = (amount * self.rate).quantize(CENT, rounding=ROUND_HALF_UP)
        # If the fee is below the configured floor, charge the floor.
        return max(fee, self.minimum)


# In PayLink, imagine an internet biller that charges different fees depending on the bill amount.
@dataclass(frozen=True)
class Tier:
    """One band of a tiered fee.

    ``up_to`` is the inclusive upper bound; ``None`` marks the last, open-ended
    band.
    """

    up_to: Decimal | None
    fee: Decimal

    def __post_init__(self) -> None:
        if self.up_to is not None:
            _require_money(self.up_to, "up_to")
        _require_money(self.fee, "fee")


@dataclass(frozen=True)
class TieredFee:
    """Charge the fee of the first band that contains the amount.

    Internet, for example: 2.00 up to 200.00 inclusive, 4.00 above that.
    """

    tiers: tuple[Tier, ...]

    def __post_init__(self) -> None:
        tiers = tuple(self.tiers)
        object.__setattr__(self, "tiers", tiers)

        if not tiers:
            raise ValueError("at least one tier is required")
        for tier in tiers:
            if not isinstance(tier, Tier):
                raise TypeError(f"tiers must be Tier instances, not {type(tier).__name__}")

        last_index = len(tiers) - 1
        for index, tier in enumerate(tiers):
            if index == last_index:
                if tier.up_to is not None:
                    raise ValueError("the last tier must be open-ended")
            elif tier.up_to is None:
                raise ValueError("only the last tier may be open-ended")

        for previous, current in zip(tiers, tiers[1:], strict=False):
            if current.up_to is not None and current.up_to <= previous.up_to:
                raise ValueError("tier boundaries must strictly increase")

    def calculate(self, amount: Decimal) -> Decimal:
        amount = _require_amount(amount)
        for tier in self.tiers:
            if tier.up_to is None or amount <= tier.up_to:
                return tier.fee
        raise AssertionError("unreachable: the last tier is open-ended")
