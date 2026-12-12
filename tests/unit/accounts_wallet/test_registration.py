import pytest
from sqlalchemy import func, select

from app.accounts_wallet.errors import WalletError
from app.accounts_wallet.models import (
    Account,
    AccountKind,
    LedgerEntry,
    VerificationLevel,
    Wallet,
)
from app.accounts_wallet.service import register_customer


def test_register_customer_creates_one_empty_basic_egp_wallet(db_session):
    account, wallet = register_customer(
        db_session,
        phone_number="01000000001",
        display_name="Mona Hassan",
    )

    assert account.kind is AccountKind.CUSTOMER
    assert account.phone_number == "01000000001"
    assert account.verification_level is VerificationLevel.BASIC
    assert wallet.account_id == account.id
    assert wallet.currency == "EGP"
    assert db_session.scalar(select(func.count()).select_from(Wallet)) == 1
    assert db_session.scalar(select(func.count()).select_from(LedgerEntry)) == 0


def test_register_customer_rejects_duplicate_phone_without_creating_second_account(db_session):
    register_customer(
        db_session,
        phone_number="01000000001",
        display_name="Mona Hassan",
    )

    with pytest.raises(WalletError, match="phone already registered"):
        register_customer(
            db_session,
            phone_number="01000000001",
            display_name="Mona Again",
        )

    assert db_session.scalar(select(func.count()).select_from(Account)) == 1
    assert db_session.scalar(select(func.count()).select_from(Wallet)) == 1
