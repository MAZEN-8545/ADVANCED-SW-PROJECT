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
        password="CorrectHorse1!",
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
        password="CorrectHorse1!",
    )

    with pytest.raises(WalletError, match="phone already registered"):
        register_customer(
            db_session,
            phone_number="01000000001",
            display_name="Mona Again",
            password="CorrectHorse1!",
        )

    assert db_session.scalar(select(func.count()).select_from(Account)) == 1
    assert db_session.scalar(select(func.count()).select_from(Wallet)) == 1


def test_concurrent_duplicate_is_translated_and_session_stays_usable(db_session, monkeypatch):
    register_customer(
        db_session,
        phone_number="01000000001",
        display_name="Mona Hassan",
        password="CorrectHorse1!",
    )
    original_scalar = db_session.scalar
    checks = 0

    def miss_the_existing_row_once(statement, *args, **kwargs):
        nonlocal checks
        checks += 1
        if checks == 1:
            return None
        return original_scalar(statement, *args, **kwargs)

    monkeypatch.setattr(db_session, "scalar", miss_the_existing_row_once)

    with pytest.raises(WalletError, match="phone already registered"):
        register_customer(
            db_session,
            phone_number="01000000001",
            display_name="Mona Again",
            password="CorrectHorse1!",
        )

    assert checks == 2
    assert db_session.scalar(select(func.count()).select_from(Account)) == 1
    assert db_session.scalar(select(func.count()).select_from(Wallet)) == 1

    account, wallet = register_customer(
        db_session,
        phone_number="01000000002",
        display_name="After Duplicate",
        password="CorrectHorse1!",
    )
    assert account.phone_number == "01000000002"
    assert wallet.account_id == account.id


def test_registration_does_not_commit_caller_session(db_session):
    register_customer(
        db_session,
        phone_number="01000000003",
        display_name="Transaction Neutral",
        password="CorrectHorse1!",
    )

    assert db_session.in_transaction()
    assert db_session.scalar(select(func.count()).select_from(Account)) == 1
    assert db_session.scalar(select(func.count()).select_from(Wallet)) == 1

    db_session.rollback()

    assert db_session.scalar(select(func.count()).select_from(Account)) == 0
    assert db_session.scalar(select(func.count()).select_from(Wallet)) == 0
