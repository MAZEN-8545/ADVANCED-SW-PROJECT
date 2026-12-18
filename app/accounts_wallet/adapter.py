"""Structural adapter from Payment Processing's WalletPort to the wallet module.

The adapter imports no payment-processing code. Payment Processing binds it at composition
time, and all methods use the caller's Session without committing or rolling back.
"""

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.accounts_wallet.errors import (
    AccountNotFoundError,
    InsufficientFundsError,
    WalletNotFoundError,
)
from app.accounts_wallet.models import LedgerEntryType, Wallet
from app.accounts_wallet.service import WalletService, find_account
from app.notifications.observers import Recipient

# Keep the support UI's ledger vocabulary stable while the domain keeps precise types.
_HISTORY_KINDS = {
    LedgerEntryType.PAYMENT_HOLD: "HOLD",
    LedgerEntryType.HOLD_RELEASE: "RELEASE",
    LedgerEntryType.PAYMENT_CAPTURE: "CAPTURE",
}


class WalletAdapter:
    """WalletPort implementation backed by WalletService and the shared Session."""

    def lock_payer(self, session: Session, payer: uuid.UUID) -> None:
        self._wallet_id(session, payer, lock=True)

    def hold(
        self,
        session: Session,
        payer: uuid.UUID,
        reference: uuid.UUID,
        total: Decimal,
    ) -> bool:
        wallet_id = self._wallet_id(session, payer)
        try:
            WalletService(session).hold(wallet_id, total, str(reference))
        except InsufficientFundsError:
            return False
        return True

    def capture(
        self,
        session: Session,
        payer: uuid.UUID,
        reference: uuid.UUID,
        total: Decimal,
    ) -> None:
        WalletService(session).capture(
            self._wallet_id(session, payer),
            total,
            str(reference),
        )

    def release(
        self,
        session: Session,
        payer: uuid.UUID,
        reference: uuid.UUID,
        total: Decimal,
    ) -> None:
        WalletService(session).release(
            self._wallet_id(session, payer),
            total,
            str(reference),
        )

    def credit_refund(
        self,
        session: Session,
        payer: uuid.UUID,
        reference: uuid.UUID,
        total: Decimal,
        approved_by: uuid.UUID,
    ) -> None:
        WalletService(session).credit_refund(
            self._wallet_id(session, payer),
            total,
            str(reference),
            approved_by,
        )

    def history(self, session: Session, reference: uuid.UUID) -> list[dict[str, Any]]:
        return [
            {
                "kind": _HISTORY_KINDS.get(entry.type, entry.type.value),
                "type": entry.type.value,
                "available": entry.available_delta,
                "held": entry.held_delta,
                "reference": entry.reference,
                "description": entry.description,
                "created_at": entry.created_at,
            }
            for entry in WalletService(session).history(str(reference))
        ]

    @staticmethod
    def _wallet_id(
        session: Session,
        payer: uuid.UUID,
        *,
        lock: bool = False,
    ) -> uuid.UUID:
        statement = select(Wallet.id).where(Wallet.account_id == payer)
        if lock:
            statement = statement.with_for_update()
        wallet_id = session.scalar(statement)
        if wallet_id is None:
            raise WalletNotFoundError(f"No wallet exists for account {payer}")
        return wallet_id


class RecipientDirectoryAdapter:
    """Read-only RecipientDirectory backed by Accounts & Wallet's public lookup."""

    def lookup(self, session: Session, account_id: uuid.UUID) -> Recipient | None:
        try:
            account = find_account(session, account_id)
        except AccountNotFoundError:
            return None
        return Recipient(
            account_id=account.id,
            phone_number=account.phone_number,
            email=account.email,
        )
