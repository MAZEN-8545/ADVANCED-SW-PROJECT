"""Accounts and Wallet application services.

Transaction contract: services never commit or roll back. The caller owns the transaction,
so future payment code can atomically run fraud checks, hold funds and record audit data.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.accounts_wallet.errors import (
    AccountBlockedError,
    AccountNotFoundError,
    DuplicateHoldError,
    HoldAmountMismatchError,
    HoldNotFoundError,
    HoldStateError,
    InsufficientFundsError,
    InvalidAmountError,
    InvalidReferenceError,
    PhoneAlreadyRegisteredError,
    TerminalCodeAlreadyRegisteredError,
    WalletNotFoundError,
)
from app.accounts_wallet.models import (
    Account,
    AccountKind,
    AccountStatus,
    Agent,
    Customer,
    FundsHold,
    HoldStatus,
    LedgerEntry,
    LedgerEntryType,
    VerificationLevel,
    Wallet,
)


@dataclass(frozen=True)
class WalletBalances:
    available: Decimal
    held: Decimal


def register_customer(
    session: Session,
    *,
    phone_number: str,
    display_name: str,
    email: str | None = None,
) -> tuple[Customer, Wallet]:
    """Create a customer and the matching empty EGP wallet.

    A phone number belongs to at most one account. The database unique constraint remains
    the final guard; the pre-check gives the API a stable domain error and the caught
    IntegrityError covers a concurrent registration of the same number.
    """
    phone_number = phone_number.strip()
    existing = session.scalar(select(Account.id).where(Account.phone_number == phone_number))
    if existing is not None:
        raise PhoneAlreadyRegisteredError("phone already registered")

    customer = Customer(
        kind=AccountKind.CUSTOMER,
        display_name=display_name,
        phone_number=phone_number,
        email=email,
        verification_level=VerificationLevel.BASIC,
    )
    session.add(customer)
    try:
        session.flush()
    except IntegrityError as error:
        # Never roll back a caller-owned session; the request boundary owns that.
        raise PhoneAlreadyRegisteredError("phone already registered") from error

    wallet = Wallet(account_id=customer.id, currency="EGP")
    session.add(wallet)
    session.flush()

    return customer, wallet


def register_agent(
    session: Session,
    *,
    phone_number: str,
    display_name: str,
    terminal_code: str,
    shop_name: str,
    shop_address: str,
    email: str | None = None,
) -> tuple[Agent, Wallet]:
    """Create a verified agent account, shop profile and empty EGP wallet (US-38/A30).

    Only an admin can reach this service through the HTTP API. Phone and terminal code are
    unique; the savepoint lets a concurrent unique violation be translated without making
    the caller's transaction unusable.
    """
    phone_number = phone_number.strip()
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
        email=email,
        verification_level=VerificationLevel.VERIFIED,
        terminal_code=terminal_code,
        shop_name=shop_name.strip(),
        shop_address=shop_address.strip(),
    )
    session.add(agent)
    try:
        with session.begin_nested():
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

    return agent, wallet


def find_account(session: Session, account_id: uuid.UUID) -> Account:
    """Return one account or raise the domain's not-found error."""
    account = session.get(Account, account_id)
    if account is None:
        raise AccountNotFoundError("account not found")
    return account


def block_account(
    session: Session,
    account_id: uuid.UUID,
    *,
    reason: str,
    blocked_until: datetime | None = None,
) -> Account:
    """Block an account; support blocks have no expiry, fraud blocks do (A11/US-26)."""
    account = find_account(session, account_id)
    account.status = AccountStatus.BLOCKED
    account.block_reason = reason.strip()
    account.blocked_until = blocked_until
    session.flush()
    return account


def unblock_account(session: Session, account_id: uuid.UUID) -> Account:
    account = find_account(session, account_id)
    account.status = AccountStatus.ACTIVE
    account.block_reason = None
    account.blocked_until = None
    session.flush()
    return account


def ensure_account_can_top_up(account: Account, *, at: datetime | None = None) -> None:
    """A24: blocked customers may read balances/history but not top up."""
    if account.is_blocked_at(at or datetime.now(UTC)):
        raise AccountBlockedError("account blocked")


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
