from sqlalchemy import func, select

from app.accounts_wallet.models import AccountKind, LedgerEntry, VerificationLevel, Wallet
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
