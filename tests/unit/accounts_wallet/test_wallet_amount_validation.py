from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.accounts_wallet.errors import InvalidAmountError
from app.accounts_wallet.models import FundsHold, HoldStatus, LedgerEntry, LedgerEntryType
from app.accounts_wallet.service import WalletService, register_customer


def _seed_available(session, wallet, amount: Decimal) -> None:
    session.add(
        LedgerEntry(
            wallet_id=wallet.id,
            type=LedgerEntryType.TOP_UP,
            available_delta=amount,
            held_delta=Decimal("0.00"),
            reference="seed-top-up",
            description="Seed available balance",
        )
    )
    session.flush()


@pytest.mark.parametrize(
    "amount",
    [Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity")],
    ids=["nan", "positive-infinity", "negative-infinity"],
)
def test_hold_rejects_non_finite_amount(db_session, amount):
    _, wallet = register_customer(
        db_session,
        phone_number="01000000010",
        display_name="Non Finite Customer",
    )
    _seed_available(db_session, wallet, Decimal("100.00"))
    service = WalletService(db_session)

    with pytest.raises(InvalidAmountError, match="finite"):
        service.hold(wallet.id, amount, "non-finite-hold")

    assert db_session.scalar(select(func.count()).select_from(FundsHold)) == 0
    assert service.balances(wallet.id).available == Decimal("100.00")
    assert service.balances(wallet.id).held == Decimal("0.00")


def test_hold_accepts_positive_amount(db_session):
    _, wallet = register_customer(
        db_session,
        phone_number="01000000011",
        display_name="Positive Amount Customer",
    )
    _seed_available(db_session, wallet, Decimal("100.00"))
    service = WalletService(db_session)

    hold = service.hold(wallet.id, Decimal("25.00"), "positive-amount-hold")

    assert hold.amount == Decimal("25.00")
    assert service.balances(wallet.id).available == Decimal("75.00")
    assert service.balances(wallet.id).held == Decimal("25.00")


@pytest.mark.parametrize("amount", [Decimal("0.00"), Decimal("-0.01"), Decimal("-100.00")])
def test_hold_rejects_non_positive_amount(db_session, amount):
    _, wallet = register_customer(
        db_session,
        phone_number="01000000012",
        display_name="Non Positive Amount Customer",
    )
    _seed_available(db_session, wallet, Decimal("100.00"))
    service = WalletService(db_session)

    with pytest.raises(InvalidAmountError, match="greater than zero"):
        service.hold(wallet.id, amount, "non-positive-amount-hold")

    assert db_session.scalar(select(func.count()).select_from(FundsHold)) == 0


@pytest.mark.parametrize("amount", [Decimal("0.00"), Decimal("-0.01"), Decimal("-100.00")])
def test_database_rejects_non_positive_funds_hold_amount(db_session, amount):
    _, wallet = register_customer(
        db_session,
        phone_number="01000000013",
        display_name="Database Constraint Customer",
    )

    db_session.add(
        FundsHold(
            wallet_id=wallet.id,
            payment_reference="invalid-database-amount",
            amount=amount,
            status=HoldStatus.HELD,
        )
    )

    with pytest.raises(IntegrityError):
        db_session.flush()

    db_session.rollback()
