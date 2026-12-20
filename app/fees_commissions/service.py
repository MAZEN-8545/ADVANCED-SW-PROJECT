"""The FeesPort adapter: price a payment and post its settlement (Slices E and G).

``quote`` is the pricing snapshot created at inquiry time. ``settle`` posts the gross
fee income and the agent commission inside the completion transaction, and ``reverse``
unwinds both inside an approved refund. The wallet module owns the ledger; this module
only calls the small ``FeeLedgerPort`` seam bound at composition time.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Protocol
from uuid import UUID

from sqlalchemy import event
from sqlalchemy.orm import Session

from app.payment_processing.contracts import (
    FeeConfigurationError,
    PayableService,
    PaymentFee,
    Principal,
)

from .cache import FeeConfigCache
from .commission import CommissionPolicy
from .config import (
    CommissionRule,
    FeesRules,
    FixedRule,
    PercentageRule,
    PromotionRule,
    TieredRule,
)
from .promotion import PromotionWindow
from .repository import FeeConfigRepository
from .strategies import FeeStrategy

ZERO = Decimal("0.00")
CENT = Decimal("0.01")
PENDING_CONFIG_WRITE = "fees_commissions.pending_config_write"


class FeeLedgerPort(Protocol):
    """Wallet-owned settlement seam; every method joins the caller's transaction."""

    def post_fee_income(self, session: Session, reference: UUID, amount: Decimal) -> None: ...

    def pay_commission(
        self, session: Session, agent: UUID, reference: UUID, amount: Decimal
    ) -> None: ...

    def reverse_fee_income(self, session: Session, reference: UUID, amount: Decimal) -> None: ...

    def reverse_commission(
        self, session: Session, agent: UUID, reference: UUID, amount: Decimal
    ) -> None: ...


def _validated_money(label: str, amount: object) -> Decimal:
    """Reject values the ledger cannot represent before any row is written."""
    if not isinstance(amount, Decimal):
        raise TypeError(f"{label} must be a Decimal")
    if not amount.is_finite():
        raise ValueError(f"{label} must be finite")
    if amount < ZERO:
        raise ValueError(f"{label} must not be negative")
    try:
        representable = amount.quantize(CENT)
    except InvalidOperation:
        raise ValueError(f"{label} must have at most two decimal places") from None
    if amount != representable:
        raise ValueError(f"{label} must have at most two decimal places")
    return amount


def _validated_fee(fee: PaymentFee) -> tuple[Decimal, Decimal]:
    amount = _validated_money("fee", fee.fee)
    commission = _validated_money("commission", fee.commission)
    if commission > amount:
        raise ValueError("commission cannot exceed the fee")
    return amount, commission


def _post_settlement(
    ledger: FeeLedgerPort | None,
    session: Session,
    payer: UUID,
    reference: UUID,
    fee: PaymentFee,
) -> None:
    amount, commission = _validated_fee(fee)
    if ledger is None:
        raise RuntimeError("a fee ledger is required to settle")
    if amount > ZERO:
        ledger.post_fee_income(session, reference, amount)
    if commission > ZERO:
        ledger.pay_commission(session, payer, reference, commission)


def _post_reversal(
    ledger: FeeLedgerPort | None,
    session: Session,
    payer: UUID,
    reference: UUID,
    fee: PaymentFee,
) -> None:
    amount, commission = _validated_fee(fee)
    if ledger is None:
        raise RuntimeError("a fee ledger is required to reverse")
    if commission > ZERO:
        ledger.reverse_commission(session, payer, reference, commission)
    if amount > ZERO:
        ledger.reverse_fee_income(session, reference, amount)


def utc_now() -> datetime:
    """The default pricing clock; aware UTC like Payment Processing's clock for promotion."""
    return datetime.now(UTC)


class FeeService:
    """Implements ``FeesPort``: pricing plus settlement posting."""

    def __init__(
        self,
        strategies: Mapping[str, FeeStrategy],
        promotion: PromotionWindow | None,
        commission: CommissionPolicy,
        clock: Callable[[], datetime] = utc_now,
        ledger: FeeLedgerPort | None = None,
    ) -> None:
        self._strategies = strategies
        self._promotion = promotion
        self._commission = commission
        self._clock = clock
        self._ledger = ledger

    @classmethod
    def from_rules(
        cls,
        rules: FeesRules,
        clock: Callable[[], datetime] = utc_now,
        ledger: FeeLedgerPort | None = None,
    ) -> FeeService:
        return cls(
            rules.strategies(),
            rules.promotion_window(),
            rules.commission_policy(),
            clock,
            ledger,
        )

    def quote(
        self,
        session: Session,
        service: PayableService,
        amount: Decimal,
        payer: Principal,
    ) -> PaymentFee:
        fee = self._rule_for(service).calculate(amount)
        if self._promotion is not None and self._promotion.is_active(
            service.biller_code, self._clock()
        ):
            fee = ZERO
        commission = self._commission.calculate(fee, payer_role=payer.role)
        return PaymentFee(fee, commission)

    def settle(
        self,
        session: Session,
        payer: UUID,
        reference: UUID,
        fee: PaymentFee,
    ) -> None:
        _post_settlement(self._ledger, session, payer, reference, fee)

    def reverse(
        self,
        session: Session,
        payer: UUID,
        reference: UUID,
        fee: PaymentFee,
        approved_by: UUID,
    ) -> None:
        _post_reversal(self._ledger, session, payer, reference, fee)

    def _rule_for(self, service: PayableService) -> FeeStrategy:
        """Exact service_id first, then the upper-cased biller code (D1)."""
        strategy = self._strategies.get(service.service_id)
        if strategy is not None:
            return strategy
        strategy = self._strategies.get(service.biller_code.strip().upper())
        if strategy is not None:
            return strategy
        raise FeeConfigurationError(
            f"no fee rule for service_id={service.service_id!r} "
            f"or biller_code={service.biller_code!r}"
        )


class ConfiguredFeeService:
    """The FR-24 ``FeesPort`` adapter backed by the cached database document."""

    def __init__(
        self,
        repository: FeeConfigRepository,
        cache: FeeConfigCache,
        clock: Callable[[], datetime] = utc_now,
        ledger: FeeLedgerPort | None = None,
    ) -> None:
        self._repository = repository
        self._cache = cache
        self._clock = clock
        self._ledger = ledger

    def current(self, session: Session) -> FeesRules:
        """Return the active rules using the same cache path as payment quoting."""
        if session.info.get(PENDING_CONFIG_WRITE):
            return self._repository.load(session)
        return self._cache.get(session)

    def quote(
        self,
        session: Session,
        service: PayableService,
        amount: Decimal,
        payer: Principal,
    ) -> PaymentFee:
        rules = self.current(session)
        return FeeService.from_rules(rules, self._clock).quote(session, service, amount, payer)

    def update_fee_rule(
        self,
        session: Session,
        key: str,
        rule: FixedRule | PercentageRule | TieredRule,
        *,
        actor: UUID | None,
        reason: str,
    ) -> FeesRules:
        """Replace one fee rule and make the result visible immediately."""
        return self._update(
            session,
            lambda current: FeesRules(
                fees={**current.fees, key: rule},
                promotion=current.promotion,
                commission=current.commission,
            ),
            actor=actor,
            reason=reason,
            action="FEE_RULE_CHANGED",
        )

    def update_promotion(
        self,
        session: Session,
        promotion: PromotionRule | None,
        *,
        actor: UUID | None,
        reason: str,
    ) -> FeesRules:
        """Set or clear the single-biller promotion window."""
        return self._update(
            session,
            lambda current: FeesRules(
                fees=current.fees,
                promotion=promotion if promotion is not None else PromotionRule(),
                commission=current.commission,
            ),
            actor=actor,
            reason=reason,
            action="PROMOTION_CHANGED",
        )

    def update_commission(
        self,
        session: Session,
        rate: Decimal,
        *,
        actor: UUID | None,
        reason: str,
    ) -> FeesRules:
        """Change the agent share after validating it as a 0..1 fraction."""
        policy = CommissionPolicy(rate)
        return self._update(
            session,
            lambda current: FeesRules(
                fees=current.fees,
                promotion=current.promotion,
                commission=CommissionRule(agent_share_of_fee=policy.rate),
            ),
            actor=actor,
            reason=reason,
            action="COMMISSION_CHANGED",
        )

    def replace_all(
        self,
        session: Session,
        rules: FeesRules,
        *,
        actor: UUID | None,
        reason: str,
    ) -> FeesRules:
        """Replace the whole document, for recovery or bulk administration."""
        return self._update(
            session,
            lambda _current: rules,
            actor=actor,
            reason=reason,
            action="CONFIG_REPLACED",
        )

    def settle(
        self,
        session: Session,
        payer: UUID,
        reference: UUID,
        fee: PaymentFee,
    ) -> None:
        _post_settlement(self._ledger, session, payer, reference, fee)

    def reverse(
        self,
        session: Session,
        payer: UUID,
        reference: UUID,
        fee: PaymentFee,
        approved_by: UUID,
    ) -> None:
        _post_reversal(self._ledger, session, payer, reference, fee)

    def _update(
        self,
        session: Session,
        mutate: Callable[[FeesRules], FeesRules],
        *,
        actor: UUID | None,
        reason: str,
        action: str,
    ) -> FeesRules:
        def validated(current: FeesRules) -> FeesRules:
            updated = mutate(current)
            self._validate(updated)
            return updated

        saved = self._repository.update(
            session,
            validated,
            actor=actor,
            reason=reason,
            action=action,
        )
        self._mark_pending_write(session)
        return saved

    def _mark_pending_write(self, session: Session) -> None:
        """Avoid publishing rules until the caller's transaction ends."""
        if session.info.get(PENDING_CONFIG_WRITE):
            return
        session.info[PENDING_CONFIG_WRITE] = True

        def _after_transaction_end(active_session: Session, _transaction) -> None:
            active_session.info.pop(PENDING_CONFIG_WRITE, None)
            self._cache.invalidate()

        event.listen(session, "after_transaction_end", _after_transaction_end, once=True)

    def _validate(self, rules: FeesRules) -> None:
        """Build every strategy/promotion/commission before writing anything."""
        FeeService.from_rules(rules, self._clock)
