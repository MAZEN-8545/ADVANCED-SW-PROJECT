"""Accounts and Wallet application services.

Transaction contract: services never commit or roll back. The caller owns the transaction,
so future payment code can atomically run fraud checks, hold funds and record audit data.
"""

import uuid
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.accounts_wallet.errors import (
    DuplicateHoldError,
    InsufficientFundsError,
    InvalidAmountError,
    InvalidReferenceError,
    WalletNotFoundError,
)
from app.accounts_wallet.models import (
    AccountKind,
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

    The phone number is unique at database level. Duplicate handling is added with its own
    test and user-facing error; this function currently implements only the happy path.
    """
    customer = Customer(
        kind=AccountKind.CUSTOMER,
        display_name=display_name,
        phone_number=phone_number,
        email=email,
        verification_level=VerificationLevel.BASIC,
    )
    session.add(customer)
    session.flush()

    wallet = Wallet(account_id=customer.id, currency="EGP")
    session.add(wallet)
    session.flush()

    return customer, wallet


class WalletService:
    """Ledger-backed wallet operations for one caller-owned session."""

    def __init__(self, session: Session) -> None:
        self._session = session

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

        wallet = self._session.scalar(
            select(Wallet).where(Wallet.id == wallet_id).with_for_update()
        )
        if wallet is None:
            raise WalletNotFoundError(f"Wallet {wallet_id} does not exist")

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
