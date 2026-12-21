"""Accounts and Wallet application services.

Transaction contract: services never commit or roll back. The caller owns the transaction,
so future payment code can atomically run fraud checks, hold funds and record audit data.
"""

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.accounts_wallet.errors import (
    AccountAlreadyBlockedError,
    AccountBlockedError,
    AccountNotBlockedError,
    AccountNotFoundError,
    CustomerOnlyError,
    DuplicateHoldError,
    HoldAmountMismatchError,
    HoldNotFoundError,
    HoldStateError,
    IdempotencyConflictError,
    InsufficientFundsError,
    InvalidAmountError,
    InvalidBlockedUntilError,
    InvalidBlockReasonError,
    InvalidCardError,
    InvalidIdempotencyKeyError,
    InvalidReferenceError,
    InvalidVerificationOutcomeError,
    PhoneAlreadyRegisteredError,
    TerminalCodeAlreadyRegisteredError,
    WalletNotFoundError,
)
from app.accounts_wallet.models import (
    PLATFORM_ACCOUNT_ID,
    Account,
    AccountKind,
    AccountStatus,
    Agent,
    Customer,
    FundsHold,
    HoldStatus,
    LedgerEntry,
    LedgerEntryType,
    TopUpMethod,
    TopUpStatus,
    VerificationLevel,
    Wallet,
    WalletTopUp,
)
from app.shared.audit import record_audit
from app.shared.passwords import hash_password


@dataclass(frozen=True)
class WalletBalances:
    available: Decimal
    held: Decimal


@dataclass(frozen=True)
class VerificationUpgradeResult:
    outcome: str
    account: Account
    reason: str | None = None


def register_customer(
    session: Session,
    *,
    phone_number: str,
    display_name: str,
    password: str,
    email: str | None = None,
) -> tuple[Customer, Wallet]:
    """Create a customer and the matching empty EGP wallet.

    A phone number belongs to at most one account. The database unique constraint remains
    the final guard; the pre-check gives the API a stable domain error and the caught
    IntegrityError covers a concurrent registration of the same number.
    """
    existing = session.scalar(select(Account.id).where(Account.phone_number == phone_number))
    if existing is not None:
        raise PhoneAlreadyRegisteredError("phone already registered")

    customer = Customer(
        kind=AccountKind.CUSTOMER,
        display_name=display_name,
        phone_number=phone_number,
        password_hash=hash_password(password),
        email=email,
        verification_level=VerificationLevel.BASIC,
    )
    try:
        with session.begin_nested():
            session.add(customer)
            session.flush()
    except IntegrityError as error:
        # Never roll back a caller-owned session; the request boundary owns that.
        if (
            session.scalar(select(Account.id).where(Account.phone_number == phone_number))
            is not None
        ):
            raise PhoneAlreadyRegisteredError("phone already registered") from error
        raise

    wallet = Wallet(account_id=customer.id, currency="EGP")
    session.add(wallet)
    session.flush()

    record_audit(
        session,
        actor_id=customer.id,
        actor_role="customer",
        action="ACCOUNT_REGISTERED",
        object_type="account",
        object_id=customer.id,
        details={
            "kind": customer.kind.value,
            "verification_level": customer.verification_level.value,
        },
    )
    return customer, wallet


def register_agent(
    session: Session,
    *,
    phone_number: str,
    display_name: str,
    password: str,
    terminal_code: str,
    shop_name: str,
    shop_address: str,
    email: str | None = None,
    actor_id: uuid.UUID | None = None,
    actor_role: str = "system",
) -> tuple[Agent, Wallet]:
    """Create a verified agent account, shop profile and empty EGP wallet (US-38/A30).

    Only an admin can reach this service through the HTTP API. Phone and terminal code are
    unique; the savepoint lets a concurrent unique violation be translated without making
    the caller's transaction unusable.
    """
    terminal_code = terminal_code.strip()

    existing_phone = session.scalar(select(Account.id).where(Account.phone_number == phone_number))
    if existing_phone is not None:
        raise PhoneAlreadyRegisteredError("phone already registered")
    existing_terminal = session.scalar(select(Agent.id).where(Agent.terminal_code == terminal_code))
    if existing_terminal is not None:
        raise TerminalCodeAlreadyRegisteredError("terminal code already registered")

    agent = Agent(
        display_name=display_name.strip(),
        phone_number=phone_number,
        password_hash=hash_password(password),
        email=email,
        verification_level=VerificationLevel.VERIFIED,
        terminal_code=terminal_code,
        shop_name=shop_name.strip(),
        shop_address=shop_address.strip(),
    )
    try:
        with session.begin_nested():
            session.add(agent)
            session.flush()
    except IntegrityError as error:
        if session.scalar(select(Account.id).where(Account.phone_number == phone_number)):
            raise PhoneAlreadyRegisteredError("phone already registered") from error
        if session.scalar(select(Agent.id).where(Agent.terminal_code == terminal_code)):
            raise TerminalCodeAlreadyRegisteredError("terminal code already registered") from error
        raise

    wallet = Wallet(account_id=agent.id, currency="EGP")
    session.add(wallet)
    session.flush()

    record_audit(
        session,
        actor_id=actor_id,
        actor_role=actor_role,
        action="AGENT_CREATED",
        object_type="account",
        object_id=agent.id,
        details={
            "kind": agent.kind.value,
            "terminal_code": agent.terminal_code,
            "verification_level": agent.verification_level.value,
        },
    )
    return agent, wallet


def find_account(session: Session, account_id: uuid.UUID) -> Account:
    """Return one account without locking it or raise the domain's not-found error."""
    account = session.get(Account, account_id)
    if account is None:
        raise AccountNotFoundError("account not found")
    return account


def find_account_by_phone(session: Session, phone_number: str) -> Account:
    """Return the one account using this phone number or raise the domain's not-found error."""
    account = session.scalar(select(Account).where(Account.phone_number == phone_number))
    if account is None:
        raise AccountNotFoundError("account not found")
    return account


def _lock_account(session: Session, account_id: uuid.UUID) -> Account:
    """Fetch an account with a row lock until the caller ends its transaction."""
    account = session.scalar(
        select(Account)
        .where(Account.id == account_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if account is None:
        raise AccountNotFoundError("account not found")
    return account


def block_account(
    session: Session,
    account_id: uuid.UUID,
    *,
    reason: str,
    blocked_until: datetime | None = None,
    actor_id: uuid.UUID | None = None,
    actor_role: str = "system",
    now: datetime | None = None,
) -> Account:
    """Block an account; support blocks have no expiry, fraud blocks do (A11/US-26).

    A block with no ``blocked_until`` is permanent. A temporary block stops restricting
    operations once the expiry passes. Blocking an already blocked account is rejected
    without overwriting the active block or adding a second audit row.
    """
    at = _current_time(now)
    reason = _block_reason(reason)
    blocked_until = _blocked_until(blocked_until, at)
    account = _lock_account(session, account_id)
    if account.is_blocked_at(at):
        raise AccountAlreadyBlockedError("account is already blocked")
    account.status = AccountStatus.BLOCKED
    account.block_reason = reason
    account.blocked_until = blocked_until
    session.flush()
    record_audit(
        session,
        actor_id=actor_id,
        actor_role=actor_role,
        action="ACCOUNT_BLOCKED",
        reason=account.block_reason,
        object_type="account",
        object_id=account.id,
        details={"blocked_until": blocked_until.isoformat() if blocked_until else None},
        occurred_at=at,
    )
    return account


def unblock_account(
    session: Session,
    account_id: uuid.UUID,
    *,
    actor_id: uuid.UUID | None = None,
    actor_role: str = "system",
) -> Account:
    account = _lock_account(session, account_id)
    if not account.is_blocked_at(datetime.now(UTC)):
        raise AccountNotBlockedError("account is not blocked")
    previous_reason = account.block_reason
    account.status = AccountStatus.ACTIVE
    account.block_reason = None
    account.blocked_until = None
    session.flush()
    record_audit(
        session,
        actor_id=actor_id,
        actor_role=actor_role,
        action="ACCOUNT_UNBLOCKED",
        object_type="account",
        object_id=account.id,
        details={"previous_reason": previous_reason},
    )
    return account


def ensure_account_can_top_up(account: Account, *, at: datetime | None = None) -> None:
    """A24: blocked customers may read balances/history but not top up."""
    if account.is_blocked_at(at or datetime.now(UTC)):
        raise AccountBlockedError("account blocked")


SIMULATED_VERIFICATION_OUTCOMES = frozenset({"approved", "rejected"})


def request_verification_upgrade(
    session: Session,
    account_id: uuid.UUID,
    *,
    simulated_outcome: str,
    actor_id: uuid.UUID | None = None,
    actor_role: str = "customer",
) -> VerificationUpgradeResult:
    """Apply a simulated customer verification check (US-02 / FR-2 / A14).

    Only customers may request the upgrade. A simulated approval moves BASIC to
    VERIFIED and records one audit row in the caller's transaction; a rejection
    leaves the account untouched. Already-verified customers receive an
    idempotent approval result without another audit row. Daily-limit enforcement
    stays in Fraud Checks and picks up the persisted level on the next payment.
    """
    if not isinstance(simulated_outcome, str) or simulated_outcome not in (
        SIMULATED_VERIFICATION_OUTCOMES
    ):
        raise InvalidVerificationOutcomeError("invalid simulated verification outcome")

    account = _lock_account(session, account_id)
    if account.kind is not AccountKind.CUSTOMER:
        raise CustomerOnlyError("only customers can request verification upgrades")

    ensure_account_can_top_up(account)

    if account.verification_level is VerificationLevel.VERIFIED:
        return VerificationUpgradeResult(outcome="approved", account=account)

    if simulated_outcome == "rejected":
        return VerificationUpgradeResult(
            outcome="rejected",
            account=account,
            reason="simulated verification was rejected",
        )

    previous_level = account.verification_level or VerificationLevel.BASIC
    account.verification_level = VerificationLevel.VERIFIED
    session.flush()
    record_audit(
        session,
        actor_id=actor_id or account.id,
        actor_role=actor_role,
        action="ACCOUNT_VERIFICATION_UPGRADED",
        object_type="account",
        object_id=account.id,
        details={
            "previous_level": previous_level.value,
            "new_level": VerificationLevel.VERIFIED.value,
        },
    )
    return VerificationUpgradeResult(outcome="approved", account=account)


class WalletService:
    """Ledger-backed wallet operations for one caller-owned session."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def wallet_for_account(self, account_id: uuid.UUID) -> Wallet:
        wallet = self._session.scalar(select(Wallet).where(Wallet.account_id == account_id))
        if wallet is None:
            raise WalletNotFoundError("wallet not found")
        return wallet

    def balances(self, wallet_id: uuid.UUID) -> WalletBalances:
        available = self._session.scalar(
            select(func.sum(LedgerEntry.available_delta)).where(LedgerEntry.wallet_id == wallet_id)
        )
        held = self._session.scalar(
            select(func.sum(LedgerEntry.held_delta)).where(LedgerEntry.wallet_id == wallet_id)
        )
        return WalletBalances(available=_as_money(available), held=_as_money(held))

    def post_fee_income(self, reference: str, amount: Decimal) -> None:
        """Credit the platform wallet with the fee charged for one payment.

        Idempotent per payment reference: repeating the posting returns without adding a
        second entry. The platform row is locked so concurrent settlements serialize.
        """
        amount = _positive_amount(amount)
        reference = _payment_reference(reference)
        wallet = self._lock_platform_wallet()
        if self._has_entry(wallet.id, reference, LedgerEntryType.FEE_INCOME, sign=1):
            return

        self._session.add(
            LedgerEntry(
                wallet_id=wallet.id,
                type=LedgerEntryType.FEE_INCOME,
                available_delta=amount,
                held_delta=Decimal("0.00"),
                reference=reference,
                description="Fee income",
            )
        )
        self._session.flush()

    def pay_commission(self, agent_account_id: uuid.UUID, reference: str, amount: Decimal) -> None:
        """Move the agent's commission from the platform wallet to the agent wallet.

        Both wallet rows are locked in UUID order, matching the top-up path, so concurrent
        settlements cannot deadlock or double-pay. Repeating the same payment is a no-op.
        """
        amount = _positive_amount(amount)
        reference = _payment_reference(reference)
        platform_wallet = self._platform_wallet()
        agent_wallet = self.wallet_for_account(agent_account_id)
        for wallet_id in sorted({platform_wallet.id, agent_wallet.id}, key=str):
            self._lock_wallet(wallet_id)

        if self._has_entry(agent_wallet.id, reference, LedgerEntryType.COMMISSION_CREDIT, sign=1):
            return

        self._session.add_all(
            [
                LedgerEntry(
                    wallet_id=platform_wallet.id,
                    type=LedgerEntryType.COMMISSION_DEBIT,
                    available_delta=-amount,
                    held_delta=Decimal("0.00"),
                    reference=reference,
                    description="Agent commission",
                ),
                LedgerEntry(
                    wallet_id=agent_wallet.id,
                    type=LedgerEntryType.COMMISSION_CREDIT,
                    available_delta=amount,
                    held_delta=Decimal("0.00"),
                    reference=reference,
                    description="Agent commission",
                ),
            ]
        )
        self._session.flush()

    def reverse_fee_income(self, reference: str, amount: Decimal) -> None:
        """Remove previously recognised fee income from the platform wallet.

        A reversal is the mirror of ``post_fee_income`` and is idempotent per reference.
        """
        amount = _positive_amount(amount)
        reference = _payment_reference(reference)
        wallet = self._lock_platform_wallet()
        if self._has_entry(wallet.id, reference, LedgerEntryType.FEE_INCOME, sign=-1):
            return

        self._session.add(
            LedgerEntry(
                wallet_id=wallet.id,
                type=LedgerEntryType.FEE_INCOME,
                available_delta=-amount,
                held_delta=Decimal("0.00"),
                reference=reference,
                description="Fee income reversal",
            )
        )
        self._session.flush()

    def reverse_commission(
        self, agent_account_id: uuid.UUID, reference: str, amount: Decimal
    ) -> None:
        """Take a previously paid commission back from the agent on refund (A22).

        The agent balance may become negative: the refund must still conserve money, so the
        agent effectively owes PayLink until later earnings cover the shortfall.
        """
        amount = _positive_amount(amount)
        reference = _payment_reference(reference)
        platform_wallet = self._platform_wallet()
        agent_wallet = self.wallet_for_account(agent_account_id)
        for wallet_id in sorted({platform_wallet.id, agent_wallet.id}, key=str):
            self._lock_wallet(wallet_id)

        if self._has_entry(agent_wallet.id, reference, LedgerEntryType.COMMISSION_CREDIT, sign=-1):
            return

        self._session.add_all(
            [
                LedgerEntry(
                    wallet_id=agent_wallet.id,
                    type=LedgerEntryType.COMMISSION_CREDIT,
                    available_delta=-amount,
                    held_delta=Decimal("0.00"),
                    reference=reference,
                    description="Agent commission reversal",
                ),
                LedgerEntry(
                    wallet_id=platform_wallet.id,
                    type=LedgerEntryType.COMMISSION_DEBIT,
                    available_delta=amount,
                    held_delta=Decimal("0.00"),
                    reference=reference,
                    description="Agent commission reversal",
                ),
            ]
        )
        self._session.flush()

    def hold(self, wallet_id: uuid.UUID, amount: Decimal, reference: str) -> FundsHold:
        """Reserve money for a payment and record the matching ledger entry."""
        amount = _positive_amount(amount)
        reference = _payment_reference(reference)

        self._lock_wallet(wallet_id)

        duplicate = self._session.scalar(
            select(FundsHold.id).where(
                FundsHold.wallet_id == wallet_id,
                FundsHold.payment_reference == reference,
            )
        )
        if duplicate is not None:
            raise DuplicateHoldError(f"A hold already exists for payment reference {reference!r}")

        balances = self.balances(wallet_id)
        if balances.available < amount:
            raise InsufficientFundsError(
                f"Wallet {wallet_id} has {balances.available} available, cannot hold {amount}"
            )

        hold = FundsHold(
            wallet_id=wallet_id,
            payment_reference=reference,
            amount=amount,
            status=HoldStatus.HELD,
        )
        self._session.add(hold)
        self._session.add(
            LedgerEntry(
                wallet_id=wallet_id,
                type=LedgerEntryType.PAYMENT_HOLD,
                available_delta=-amount,
                held_delta=amount,
                reference=reference,
                description="Funds held for payment",
            )
        )
        self._session.flush()
        return hold

    def capture(self, wallet_id: uuid.UUID, amount: Decimal, reference: str) -> None:
        """Convert a held amount into a completed payment.

        Repeating an identical capture is a no-op so biller callbacks and re-queries can
        safely converge on the same terminal state.
        """
        amount = _positive_amount(amount)
        reference = _payment_reference(reference)
        self._lock_wallet(wallet_id)
        hold = self._lock_hold(wallet_id, reference)
        _require_hold_amount(hold, amount)

        if hold.status is HoldStatus.CAPTURED:
            return
        if hold.status is not HoldStatus.HELD:
            raise HoldStateError(f"Cannot capture hold in state {hold.status} for {reference!r}")

        self._session.add(
            LedgerEntry(
                wallet_id=wallet_id,
                type=LedgerEntryType.PAYMENT_CAPTURE,
                available_delta=Decimal("0.00"),
                held_delta=-amount,
                reference=reference,
                description="Funds captured for payment",
            )
        )
        hold.status = HoldStatus.CAPTURED
        hold.resolved_at = datetime.now(UTC)
        self._session.flush()

    def release(self, wallet_id: uuid.UUID, amount: Decimal, reference: str) -> None:
        """Return a held amount to the available balance.

        Repeating an identical release is a no-op so failure handling and reconciliation
        can safely converge on the same terminal state.
        """
        amount = _positive_amount(amount)
        reference = _payment_reference(reference)
        self._lock_wallet(wallet_id)
        hold = self._lock_hold(wallet_id, reference)
        _require_hold_amount(hold, amount)

        if hold.status is HoldStatus.RELEASED:
            return
        if hold.status is not HoldStatus.HELD:
            raise HoldStateError(f"Cannot release hold in state {hold.status} for {reference!r}")

        self._session.add(
            LedgerEntry(
                wallet_id=wallet_id,
                type=LedgerEntryType.HOLD_RELEASE,
                available_delta=amount,
                held_delta=-amount,
                reference=reference,
                description="Funds released for payment",
            )
        )
        hold.status = HoldStatus.RELEASED
        hold.resolved_at = datetime.now(UTC)
        self._session.flush()

    def credit_refund(
        self,
        wallet_id: uuid.UUID,
        amount: Decimal,
        reference: str,
        approved_by: uuid.UUID | None = None,
    ) -> None:
        """Credit a refund for a captured payment exactly once.

        The wallet and hold rows are locked before the refund lookup, so concurrent
        approvals serialize and only one REFUND entry can be written.
        """
        amount = _positive_amount(amount)
        reference = _payment_reference(reference)
        self._lock_wallet(wallet_id)
        hold = self._lock_hold(wallet_id, reference)
        _require_hold_amount(hold, amount)

        if hold.status is not HoldStatus.CAPTURED:
            raise HoldStateError(f"Cannot refund hold in state {hold.status} for {reference!r}")

        existing = self._session.scalar(
            select(LedgerEntry.id).where(
                LedgerEntry.wallet_id == wallet_id,
                LedgerEntry.reference == reference,
                LedgerEntry.type == LedgerEntryType.REFUND,
            )
        )
        if existing is not None:
            return

        description = (
            f"Refund approved by {approved_by}" if approved_by is not None else "Refund credited"
        )
        self._session.add(
            LedgerEntry(
                wallet_id=wallet_id,
                type=LedgerEntryType.REFUND,
                available_delta=amount,
                held_delta=Decimal("0.00"),
                reference=reference,
                description=description,
            )
        )
        self._session.flush()

    def history(self, reference: str) -> list[LedgerEntry]:
        """Return every ledger entry recorded for one payment reference."""
        reference = _payment_reference(reference)
        return list(
            self._session.scalars(
                select(LedgerEntry)
                .where(LedgerEntry.reference == reference)
                .order_by(LedgerEntry.created_at, LedgerEntry.id)
            )
        )

    def history_page(
        self, wallet_id: uuid.UUID, *, limit: int, offset: int
    ) -> tuple[list[LedgerEntry], int]:
        """Return one wallet's newest ledger entries plus the total row count."""
        total = self._session.scalar(
            select(func.count()).select_from(LedgerEntry).where(LedgerEntry.wallet_id == wallet_id)
        )
        items = list(
            self._session.scalars(
                select(LedgerEntry)
                .where(LedgerEntry.wallet_id == wallet_id)
                .order_by(LedgerEntry.created_at.desc(), LedgerEntry.id.desc())
                .limit(limit)
                .offset(offset)
            )
        )
        return items, int(total or 0)

    def top_up_by_card(
        self,
        account_id: uuid.UUID,
        *,
        amount: Decimal,
        card_token: str,
        idempotency_key: str,
        actor_id: uuid.UUID | None = None,
        actor_role: str = "customer",
    ) -> WalletTopUp:
        """Credit a simulated card top-up exactly once per idempotency key (US-05)."""
        amount = _positive_amount(amount)
        key = _idempotency_key(idempotency_key)
        token = card_token.strip().lower()
        wallet = self.wallet_for_account(account_id)
        fingerprint = _top_up_fingerprint(TopUpMethod.SIMULATED_CARD, amount, token)

        existing = self._session.scalar(
            select(WalletTopUp).where(
                WalletTopUp.wallet_id == wallet.id,
                WalletTopUp.idempotency_key == key,
            )
        )
        if existing is not None:
            return _replay_top_up(existing, fingerprint)

        account = find_account(self._session, account_id)
        ensure_account_can_top_up(account)

        if not token:
            raise InvalidCardError("invalid simulated card")
        if token.startswith("ok"):
            succeeded = True
            failure_reason = None
        elif token.startswith("declined"):
            succeeded = False
            failure_reason = "card declined"
        else:
            raise InvalidCardError("invalid simulated card")

        reference = f"topup-{uuid.uuid4().hex}"
        resolved_at = datetime.now(UTC)
        top_up = WalletTopUp(
            wallet_id=wallet.id,
            initiated_by_id=account_id,
            amount=amount,
            method=TopUpMethod.SIMULATED_CARD,
            status=TopUpStatus.COMPLETED if succeeded else TopUpStatus.FAILED,
            reference=reference,
            idempotency_key=key,
            request_fingerprint=fingerprint,
            failure_reason=failure_reason,
            resolved_at=resolved_at,
        )
        entry = None
        if succeeded:
            entry = LedgerEntry(
                id=uuid.uuid4(),
                wallet_id=wallet.id,
                type=LedgerEntryType.TOP_UP,
                available_delta=amount,
                held_delta=Decimal("0.00"),
                reference=reference,
                description="Card top-up",
            )
            top_up.ledger_entry_id = entry.id

        try:
            with self._session.begin_nested():
                self._session.add(top_up)
                if entry is not None:
                    self._session.add(entry)
                self._session.flush()
        except IntegrityError as error:
            existing = self._session.scalar(
                select(WalletTopUp).where(
                    WalletTopUp.wallet_id == wallet.id,
                    WalletTopUp.idempotency_key == key,
                )
            )
            if existing is None:
                raise
            return _replay_top_up(existing, fingerprint, error)

        record_audit(
            self._session,
            actor_id=actor_id or account_id,
            actor_role=actor_role,
            action="WALLET_TOP_UP_CARD",
            reason=failure_reason or "simulated card top-up",
            object_type="wallet_top_up",
            object_id=top_up.id,
            details={
                "status": top_up.status.value,
                "amount": str(amount),
                "wallet_id": str(wallet.id),
                "reference": reference,
            },
            occurred_at=resolved_at,
        )
        return top_up

    def top_up_by_agent_cash(
        self,
        agent_account_id: uuid.UUID,
        *,
        customer_phone_number: str,
        amount: Decimal,
        idempotency_key: str,
        actor_id: uuid.UUID | None = None,
        actor_role: str = "agent",
    ) -> WalletTopUp:
        """Move cash from an agent wallet to a customer wallet in one transaction (US-06).

        Both wallet rows are locked in UUID order so concurrent agent top-ups cannot
        overdraw the agent or deadlock each other. The idempotency row is scoped to the
        credited customer wallet and records the initiating agent in its fingerprint.
        """
        amount = _positive_amount(amount)
        key = _idempotency_key(idempotency_key)
        phone_number = customer_phone_number

        agent = find_account(self._session, agent_account_id)
        customer = self._session.scalar(
            select(Account).where(
                Account.phone_number == phone_number,
                Account.kind == AccountKind.CUSTOMER,
            )
        )
        if customer is None:
            raise AccountNotFoundError("customer account not found")

        customer_wallet = self.wallet_for_account(customer.id)
        fingerprint = _top_up_fingerprint(
            TopUpMethod.AGENT_CASH,
            amount,
            f"{agent.id}:{customer.id}",
        )
        existing = self._session.scalar(
            select(WalletTopUp).where(
                WalletTopUp.wallet_id == customer_wallet.id,
                WalletTopUp.idempotency_key == key,
            )
        )
        if existing is not None:
            return _replay_top_up(existing, fingerprint)

        ensure_account_can_top_up(agent)
        ensure_account_can_top_up(customer)

        agent_wallet = self.wallet_for_account(agent.id)
        for wallet_id in sorted({agent_wallet.id, customer_wallet.id}, key=str):
            self._lock_wallet(wallet_id)

        agent_balances = self.balances(agent_wallet.id)
        if agent_balances.available < amount:
            raise InsufficientFundsError(
                f"agent wallet has {agent_balances.available} available, " f"cannot top up {amount}"
            )

        reference = f"topup-{uuid.uuid4().hex}"
        credit = LedgerEntry(
            id=uuid.uuid4(),
            wallet_id=customer_wallet.id,
            type=LedgerEntryType.TOP_UP,
            available_delta=amount,
            held_delta=Decimal("0.00"),
            reference=reference,
            description="Agent cash top-up",
        )
        debit = LedgerEntry(
            id=uuid.uuid4(),
            wallet_id=agent_wallet.id,
            type=LedgerEntryType.TOP_UP,
            available_delta=-amount,
            held_delta=Decimal("0.00"),
            reference=reference,
            description="Agent cash top-up debit",
        )
        top_up = WalletTopUp(
            wallet_id=customer_wallet.id,
            initiated_by_id=agent.id,
            amount=amount,
            method=TopUpMethod.AGENT_CASH,
            status=TopUpStatus.COMPLETED,
            reference=reference,
            idempotency_key=key,
            request_fingerprint=fingerprint,
            ledger_entry_id=credit.id,
            resolved_at=datetime.now(UTC),
        )

        try:
            with self._session.begin_nested():
                self._session.add_all([top_up, credit, debit])
                self._session.flush()
        except IntegrityError as error:
            existing = self._session.scalar(
                select(WalletTopUp).where(
                    WalletTopUp.wallet_id == customer_wallet.id,
                    WalletTopUp.idempotency_key == key,
                )
            )
            if existing is None:
                raise
            return _replay_top_up(existing, fingerprint, error)

        record_audit(
            self._session,
            actor_id=actor_id or agent.id,
            actor_role=actor_role,
            action="WALLET_TOP_UP_AGENT",
            reason="agent cash top-up",
            object_type="wallet_top_up",
            object_id=top_up.id,
            details={
                "status": top_up.status.value,
                "amount": str(amount),
                "agent_id": str(agent.id),
                "customer_id": str(customer.id),
                "reference": reference,
            },
            occurred_at=top_up.resolved_at,
        )
        return top_up

    def _platform_wallet(self, *, lock: bool = False) -> Wallet:
        statement = select(Wallet).where(Wallet.account_id == PLATFORM_ACCOUNT_ID)
        if lock:
            statement = statement.with_for_update()
        wallet = self._session.scalar(statement)
        if wallet is None:
            raise WalletNotFoundError("platform wallet is not provisioned; apply migration 0009")
        return wallet

    def _lock_platform_wallet(self) -> Wallet:
        return self._platform_wallet(lock=True)

    def _has_entry(
        self,
        wallet_id: uuid.UUID,
        reference: str,
        entry_type: LedgerEntryType,
        *,
        sign: int,
    ) -> bool:
        if sign > 0:
            direction = LedgerEntry.available_delta > 0
        else:
            direction = LedgerEntry.available_delta < 0
        return (
            self._session.scalar(
                select(LedgerEntry.id).where(
                    LedgerEntry.wallet_id == wallet_id,
                    LedgerEntry.reference == reference,
                    LedgerEntry.type == entry_type,
                    direction,
                )
            )
            is not None
        )

    def _lock_wallet(self, wallet_id: uuid.UUID) -> Wallet:
        wallet = self._session.scalar(
            select(Wallet).where(Wallet.id == wallet_id).with_for_update()
        )
        if wallet is None:
            raise WalletNotFoundError(f"Wallet {wallet_id} does not exist")
        return wallet

    def _lock_hold(self, wallet_id: uuid.UUID, reference: str) -> FundsHold:
        hold = self._session.scalar(
            select(FundsHold)
            .where(
                FundsHold.wallet_id == wallet_id,
                FundsHold.payment_reference == reference,
            )
            .with_for_update()
        )
        if hold is None:
            raise HoldNotFoundError(
                f"No hold exists for payment reference {reference!r} in wallet {wallet_id}"
            )
        return hold


def _as_money(value: Decimal | int | float | None) -> Decimal:
    if value is None:
        return Decimal("0.00")
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def _block_reason(reason: str) -> str:
    if not isinstance(reason, str):
        raise InvalidBlockReasonError("block reason must not be empty")
    trimmed = reason.strip()
    if not trimmed:
        raise InvalidBlockReasonError("block reason must not be empty")
    if len(trimmed) > 200:
        raise InvalidBlockReasonError("block reason must be at most 200 characters")
    return trimmed


def _current_time(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(UTC)
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _blocked_until(value: datetime | None, now: datetime | None = None) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, datetime):
        raise InvalidBlockedUntilError("blocked_until must be a datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise InvalidBlockedUntilError("blocked_until must include a timezone")
    value = value.astimezone(UTC)
    if value <= _current_time(now):
        raise InvalidBlockedUntilError("blocked_until must be in the future")
    return value


def _positive_amount(amount: Decimal) -> Decimal:
    if not isinstance(amount, Decimal):
        amount = Decimal(str(amount))
    if not amount.is_finite():
        raise InvalidAmountError("Amount must be finite")
    amount = amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if amount <= 0:
        raise InvalidAmountError("Amount must be greater than zero")
    return amount


def _payment_reference(reference: str) -> str:
    reference = reference.strip()
    if not reference:
        raise InvalidReferenceError("Payment reference must not be empty")
    if len(reference) > 64:
        raise InvalidReferenceError("Payment reference must be at most 64 characters")
    return reference


def _require_hold_amount(hold: FundsHold, amount: Decimal) -> None:
    if hold.amount != amount:
        raise HoldAmountMismatchError(
            f"Hold for payment reference {hold.payment_reference!r} is {hold.amount}, "
            f"not {amount}"
        )


def _idempotency_key(value: str) -> str:
    key = value.strip()
    if not key or len(key) > 64:
        raise InvalidIdempotencyKeyError("idempotency key must be 1 to 64 characters")
    return key


def _top_up_fingerprint(method: TopUpMethod, amount: Decimal, detail: str) -> str:
    payload = json.dumps(
        {"amount": format(amount, ".2f"), "detail": detail, "method": method.value},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _replay_top_up(
    top_up: WalletTopUp,
    fingerprint: str,
    cause: Exception | None = None,
) -> WalletTopUp:
    if top_up.request_fingerprint != fingerprint:
        error = IdempotencyConflictError("idempotency key reused with a different request")
        if cause is not None:
            raise error from cause
        raise error
    return top_up
