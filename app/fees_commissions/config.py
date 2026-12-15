"""Fee, promotion and commission configuration (Slice E, FR-24 interim YAML).

The loader reads the existing ``config/business_rules.yaml`` without changing
it. Monetary values are parsed directly into ``Decimal`` by pydantic; they are
never routed through ``float``.
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal, DecimalException
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

from .commission import CommissionPolicy
from .promotion import PromotionWindow
from .strategies import FeeStrategy, FixedFee, PercentageFee, Tier, TieredFee

BUSINESS_RULES = Path(__file__).resolve().parents[2] / "config" / "business_rules.yaml"

ZERO = Decimal("0.00")

# Mirrors Payment Processing's upper bound; percentage fees must stay quantisable
# at this amount under the default 28-digit Decimal context.
MAX_BILL_AMOUNT = Decimal("999999999999.99")


class FixedRule(BaseModel):
    """Configuration for a flat fee."""

    type: Literal["fixed"]
    amount: Decimal


class PercentageRule(BaseModel):
    """Configuration for a percentage fee with a floor."""

    type: Literal["percentage"]
    rate: Decimal
    minimum: Decimal = ZERO
    rounding: str = "ROUND_HALF_UP"

    @field_validator("rounding")
    @classmethod
    def must_be_half_up(cls, value: str) -> str:
        if value != "ROUND_HALF_UP":
            raise ValueError("rounding must be ROUND_HALF_UP")
        return value


class TierConfig(BaseModel):
    """One configured band: a bounded ``up_to`` or the open-ended ``above``."""

    up_to: Decimal | None = None
    above: Decimal | None = None
    fee: Decimal


class TieredRule(BaseModel):
    """Configuration for a tiered fee; only the last band may be open-ended."""

    type: Literal["tiered"]
    tiers: tuple[TierConfig, ...]

    @model_validator(mode="after")
    def validate_tiers(self) -> TieredRule:
        tiers = self.tiers
        if not tiers:
            raise ValueError("at least one tier is required")

        last = len(tiers) - 1
        for index, tier in enumerate(tiers):
            if tier.up_to is not None and tier.up_to <= ZERO:
                raise ValueError("bounded tiers must have a positive 'up_to'")
            if index == last:
                if tier.above is None or tier.up_to is not None:
                    raise ValueError("the last tier must be open-ended with 'above'")
                if tier.above <= ZERO:
                    raise ValueError("the last tier must have a positive 'above'")
                if index > 0 and tier.above != tiers[index - 1].up_to:
                    raise ValueError("'above' must equal the previous 'up_to'")
            elif tier.up_to is None or tier.above is not None:
                raise ValueError("only the last tier may be open-ended")
        return self


FeeRule = Annotated[FixedRule | PercentageRule | TieredRule, Field(discriminator="type")]


class PromotionRule(BaseModel):
    """The optional single-biller promotion window."""

    biller: str | None = None
    start_date: date | None = None
    end_date: date | None = None


class CommissionRule(BaseModel):
    """The share of the charged fee paid to an agent."""

    agent_share_of_fee: Decimal


class FeesRules(BaseModel):
    """The ``fees``/``promotion``/``commission`` sections of the YAML file."""

    fees: dict[str, FeeRule]
    promotion: PromotionRule = Field(default_factory=PromotionRule)
    commission: CommissionRule

    @classmethod
    def load(cls, path: Path = BUSINESS_RULES) -> FeesRules:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        return cls.model_validate(data)

    def strategies(self) -> dict[str, FeeStrategy]:
        return {key: _build_strategy(rule) for key, rule in self.fees.items()}

    def promotion_window(self) -> PromotionWindow | None:
        promotion = self.promotion
        if promotion.biller is None and promotion.start_date is None and promotion.end_date is None:
            return None
        if promotion.biller is None or promotion.start_date is None or promotion.end_date is None:
            raise ValueError("promotion requires biller, start_date and end_date")
        return PromotionWindow(promotion.biller, promotion.start_date, promotion.end_date)

    def commission_policy(self) -> CommissionPolicy:
        return CommissionPolicy(self.commission.agent_share_of_fee)


def _build_strategy(rule: FixedRule | PercentageRule | TieredRule) -> FeeStrategy:
    if isinstance(rule, FixedRule):
        return FixedFee(rule.amount)
    if isinstance(rule, PercentageRule):
        _require_representable_rate(rule.rate)
        return PercentageFee(rule.rate, rule.minimum)
    return TieredFee(
        tuple(
            Tier(tier.up_to, tier.fee) if tier.up_to is not None else Tier(None, tier.fee)
            for tier in rule.tiers
        )
    )


def _require_representable_rate(rate: Decimal) -> Decimal:
    """Reject rates whose fee cannot be quantised at the maximum bill amount."""
    try:
        (MAX_BILL_AMOUNT * rate).quantize(ZERO, rounding=ROUND_HALF_UP)
    except DecimalException:
        raise ValueError(
            f"percentage rate {rate} cannot be represented at the maximum bill amount"
        ) from None
    return rate
