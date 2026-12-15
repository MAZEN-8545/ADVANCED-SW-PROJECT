"""Agent commission policy (US-22, FR-17, decisions A7/A22).

Pure maths only: the policy prices the commission snapshot. Payment Processing
decides *when* it is posted by calling ``FeesPort.settle`` only after a
successful completion.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

CENT = Decimal("0.01")
ZERO = Decimal("0.00")
ONE = Decimal("1.00")


def _require_rate(rate: Decimal) -> Decimal:
    """A commission share is a Decimal fraction between 0 and 1."""
    if not isinstance(rate, Decimal):
        raise TypeError(f"rate must be a Decimal, not {type(rate).__name__}")
    if not rate.is_finite():
        raise ValueError("rate must be finite")
    if rate < ZERO:
        raise ValueError("rate must not be negative")
    if rate > ONE:
        raise ValueError("rate must not be greater than 1")
    return rate


def _require_fee(service_fee: Decimal) -> Decimal:
    """The commission base is the charged service fee, never the bill amount."""
    if not isinstance(service_fee, Decimal):
        raise TypeError(f"service_fee must be a Decimal, not {type(service_fee).__name__}")
    if not service_fee.is_finite():
        raise ValueError("service_fee must be finite")
    if service_fee < ZERO:
        raise ValueError("service_fee must not be negative")
    try:
        quantised = service_fee.quantize(CENT)
    except InvalidOperation:
        raise ValueError("service_fee must have at most 2 decimal places") from None
    if service_fee != quantised:
        raise ValueError("service_fee must have at most 2 decimal places")
    return service_fee


@dataclass(frozen=True)
class CommissionPolicy:
    """Price an agent's commission from the fee actually charged."""

    rate: Decimal

    def __post_init__(self) -> None:
        _require_rate(self.rate)

    def calculate(self, service_fee: Decimal, *, payer_role: str) -> Decimal:
        """Return the agent commission, or 0.00 for any non-agent payer."""
        service_fee = _require_fee(service_fee)
        if not isinstance(payer_role, str):
            raise TypeError(f"payer_role must be a str, not {type(payer_role).__name__}")
        if payer_role.strip().lower() != "agent":
            return ZERO
        return (service_fee * self.rate).quantize(CENT, rounding=ROUND_HALF_UP)
