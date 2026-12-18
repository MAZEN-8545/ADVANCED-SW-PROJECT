"""Fraud Checks application service (Chain of Responsibility).

The service implements Payment Processing's ``FraudPort``: it runs under the
caller's payer lock and transaction, never commits or rolls back, and records the
payment attempt exactly once before returning a rejection reason or ``None``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from typing import Protocol
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.accounts_wallet.errors import AccountAlreadyBlockedError, AccountNotFoundError
from app.accounts_wallet.models import Account, AccountKind, VerificationLevel
from app.accounts_wallet.service import block_account
from app.payment_processing.contracts import Principal
from app.payment_processing.models import Payment
from app.payment_processing.state import PaymentStatus

from .config import FraudRules
from .models import FraudAttempt

REASON_ACCOUNT_BLOCKED = "account blocked"
REASON_SINGLE_PAYMENT_LIMITS = "outside single-payment limits"
REASON_DAILY_LIMIT = "daily limit exceeded"
REASON_VELOCITY_LIMIT = "velocity limit exceeded"

# A2: held/sent/unknown/completed consume the daily allowance; fee excluded (A3).
COMMITTED_STATUSES = (
    PaymentStatus.FUNDS_HELD,
    PaymentStatus.SENT_TO_BILLER,
    PaymentStatus.UNKNOWN,
    PaymentStatus.COMPLETED,
)
ZERO = Decimal("0.00")


def utc_now() -> datetime:
    return datetime.now(UTC)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


@dataclass(frozen=True)
class FraudContext:
    session: Session
    payer: Principal
    account: Account
    reference: UUID
    amount: Decimal
    now: datetime
    rules: FraudRules


class FraudCheck(Protocol):
    def __call__(self, context: FraudContext) -> str | None: ...


@dataclass(frozen=True)
class BlockedAccountCheck:
    """Reject payments while a permanent or unexpired temporary block is active (A24)."""

    def __call__(self, context: FraudContext) -> str | None:
        if context.account.is_blocked_at(context.now):
            return REASON_ACCOUNT_BLOCKED
        return None


@dataclass(frozen=True)
class SinglePaymentLimitCheck:
    """Reject amounts outside the configured min/max inclusive bounds (US-23)."""

    def __call__(self, context: FraudContext) -> str | None:
        limits = context.rules.limits.single_payment
        if context.amount < limits.min or context.amount > limits.max:
            return REASON_SINGLE_PAYMENT_LIMITS
        return None


@dataclass(frozen=True)
class DailyLimitCheck:
    """Reject when committed bill amounts today plus this amount exceed the limit (A2-A5)."""

    def __call__(self, context: FraudContext) -> str | None:
        rules = context.rules
        if (
            context.payer.role == "agent"
            or context.account.kind is AccountKind.AGENT
            or context.account.verification_level is VerificationLevel.VERIFIED
        ):
            level = "verified"
        else:
            level = "basic"
        limit = rules.limits.daily_payment_limit[level]

        local_zone = ZoneInfo(rules.timezone)
        local_day = context.now.astimezone(local_zone).date()
        day_start = datetime.combine(local_day, time.min, tzinfo=local_zone).astimezone(UTC)
        day_end = datetime.combine(
            local_day + timedelta(days=1), time.min, tzinfo=local_zone
        ).astimezone(UTC)

        committed = context.session.scalar(
            select(func.coalesce(func.sum(Payment.amount), ZERO)).where(
                Payment.payer_id == context.payer.account_id,
                Payment.reference != context.reference,
                Payment.status.in_(COMMITTED_STATUSES),
                Payment.created_at >= day_start,
                Payment.created_at < day_end,
            )
        )
        if (committed or ZERO) + context.amount > limit:
            return REASON_DAILY_LIMIT
        return None


@dataclass(frozen=True)
class VelocityCheck:
    """Reject the 6th attempt in the sliding window and temporarily block (US-24/A11)."""

    def __call__(self, context: FraudContext) -> str | None:
        velocity = context.rules.velocity
        window_start = context.now - timedelta(seconds=velocity.window_seconds)
        recorded = set(
            context.session.scalars(
                select(FraudAttempt.reference).where(
                    FraudAttempt.payer_id == context.payer.account_id,
                    FraudAttempt.reference != context.reference,
                    FraudAttempt.attempted_at >= window_start,
                    FraudAttempt.attempted_at <= context.now,
                )
            )
        )
        payments = set(
            context.session.scalars(
                select(Payment.reference).where(
                    Payment.payer_id == context.payer.account_id,
                    Payment.reference != context.reference,
                    Payment.created_at >= window_start,
                    Payment.created_at <= context.now,
                )
            )
        )
        if len(recorded | payments) < velocity.max_payments:
            return None

        blocked_until = context.now + timedelta(minutes=velocity.block_minutes)
        try:
            block_account(
                context.session,
                context.payer.account_id,
                reason=REASON_VELOCITY_LIMIT,
                blocked_until=blocked_until,
                now=context.now,
            )
        except AccountAlreadyBlockedError:
            # A concurrent support block already made the account blocked.
            pass
        return REASON_VELOCITY_LIMIT


class FraudService:
    """Pure-rules ``FraudPort`` implementation with the default check chain."""

    def __init__(
        self,
        rules: FraudRules | None = None,
        clock: Callable[[], datetime] = utc_now,
        checks: tuple[FraudCheck, ...] | None = None,
    ) -> None:
        self._rules = rules if rules is not None else FraudRules.load()
        self._clock = clock
        self._checks = checks or (
            BlockedAccountCheck(),
            VelocityCheck(),
            SinglePaymentLimitCheck(),
            DailyLimitCheck(),
        )

    @property
    def rules(self) -> FraudRules:
        return self._rules

    @classmethod
    def from_rules(
        cls,
        rules: FraudRules,
        clock: Callable[[], datetime] = utc_now,
    ) -> FraudService:
        return cls(rules, clock)

    def rejection_reason(
        self,
        session: Session,
        payer: Principal,
        reference: UUID,
        amount: Decimal,
    ) -> str | None:
        return self.evaluate(session, payer, reference, amount).reason

    def evaluate(
        self,
        session: Session,
        payer: Principal,
        reference: UUID,
        amount: Decimal,
    ) -> FraudDecision:
        now = _as_utc(self._clock())
        account = session.scalar(
            select(Account)
            .where(Account.id == payer.account_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if account is None:
            raise AccountNotFoundError("account not found")

        context = FraudContext(
            session=session,
            payer=payer,
            account=account,
            reference=reference,
            amount=amount,
            now=now,
            rules=self._rules,
        )
        reason: str | None = None
        for check in self._checks:
            reason = check(context)
            if reason is not None:
                break

        _record_attempt(session, payer.account_id, reference, amount, now, reason)
        return FraudDecision(reason=reason, recorded=True)


@dataclass(frozen=True)
class FraudDecision:
    reason: str | None
    recorded: bool = True

    @property
    def allowed(self) -> bool:
        return self.reason is None


def _record_attempt(
    session: Session,
    payer_id: UUID,
    reference: UUID,
    amount: Decimal,
    attempted_at: datetime,
    rejection_reason: str | None,
) -> None:
    """Persist one attempt per payment reference in the caller's transaction."""
    existing = session.get(FraudAttempt, reference)
    if existing is None:
        session.add(
            FraudAttempt(
                reference=reference,
                payer_id=payer_id,
                amount=amount,
                attempted_at=attempted_at,
                rejection_reason=rejection_reason,
            )
        )
    elif rejection_reason is not None and existing.rejection_reason is None:
        existing.rejection_reason = rejection_reason
    session.flush()


class FraudAdapter(FraudService):
    """Structural ``FraudPort`` adapter (the public composition binding)."""


# Convenience function for callers that do not need a service instance.
def rejection_reason(
    session: Session,
    payer: Principal,
    reference: UUID,
    amount: Decimal,
    *,
    rules: FraudRules | None = None,
    clock: Callable[[], datetime] = utc_now,
) -> str | None:
    return FraudService(rules, clock).rejection_reason(session, payer, reference, amount)
