"""Structural adapter from the FeesPort settlement seam to the wallet ledger.

Fees and Commissions owns pricing. Accounts and Wallet owns the platform account, the
agent wallets and the double-entry rows. This adapter is bound at composition time and
never commits or rolls back; every write joins the caller's payment transaction.
"""

import uuid
from decimal import Decimal

from sqlalchemy.orm import Session

from app.accounts_wallet.service import WalletService


class FeeLedgerAdapter:
    """Post fee income and agent commission through ``WalletService``."""

    def post_fee_income(self, session: Session, reference: uuid.UUID, amount: Decimal) -> None:
        WalletService(session).post_fee_income(str(reference), amount)

    def pay_commission(
        self,
        session: Session,
        agent: uuid.UUID,
        reference: uuid.UUID,
        amount: Decimal,
    ) -> None:
        WalletService(session).pay_commission(agent, str(reference), amount)

    def reverse_fee_income(self, session: Session, reference: uuid.UUID, amount: Decimal) -> None:
        WalletService(session).reverse_fee_income(str(reference), amount)

    def reverse_commission(
        self,
        session: Session,
        agent: uuid.UUID,
        reference: uuid.UUID,
        amount: Decimal,
    ) -> None:
        WalletService(session).reverse_commission(agent, str(reference), amount)
