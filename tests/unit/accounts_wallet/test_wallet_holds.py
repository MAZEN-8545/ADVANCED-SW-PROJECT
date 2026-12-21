from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.accounts_wallet.errors import DuplicateHoldError, InsufficientFundsError
from app.accounts_wallet.models import (
    FundsHold,
    HoldStatus,
    LedgerEntry,
    LedgerEntryType,
)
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


def test_hold_moves_funds_from_available_to_held(db_session):
    _, wallet = register_customer(
        db_session,
        phone_number="01000000002",
        display_name="Hold Customer",
        password="CorrectHorse1!",
    )
    _seed_available(db_session, wallet, Decimal("500.00"))
    service = WalletService(db_session)

    hold = service.hold(wallet.id, Decimal("352.50"), "payment-hold-1")

    assert hold.status is HoldStatus.HELD
    assert hold.amount == Decimal("352.50")
    balances = service.balances(wallet.id)
    assert balances.available == Decimal("147.50")
    assert balances.held == Decimal("352.50")

    entry = db_session.scalar(
        select(LedgerEntry).where(LedgerEntry.type == LedgerEntryType.PAYMENT_HOLD)
    )
    assert entry is not None
    assert entry.reference == "payment-hold-1"
    assert entry.available_delta == Decimal("-352.50")
    assert entry.held_delta == Decimal("352.50")


def test_hold_with_insufficient_funds_writes_nothing(db_session):
    _, wallet = register_customer(
        db_session,
        phone_number="01000000003",
        display_name="Short Balance Customer",
        password="CorrectHorse1!",
    )
    _seed_available(db_session, wallet, Decimal("100.00"))
    service = WalletService(db_session)

    with pytest.raises(InsufficientFundsError):
        service.hold(wallet.id, Decimal("100.01"), "payment-hold-2")

    assert db_session.scalar(select(func.count()).select_from(FundsHold)) == 0
    balances = service.balances(wallet.id)
    assert balances.available == Decimal("100.00")
    assert balances.held == Decimal("0.00")


def test_duplicate_hold_for_same_payment_is_rejected(db_session):
    _, wallet = register_customer(
        db_session,
        phone_number="01000000004",
        display_name="Duplicate Hold Customer",
        password="CorrectHorse1!",
    )
    _seed_available(db_session, wallet, Decimal("500.00"))
    service = WalletService(db_session)

    service.hold(wallet.id, Decimal("200.00"), "payment-hold-3")

    with pytest.raises(DuplicateHoldError):
        service.hold(wallet.id, Decimal("200.00"), "payment-hold-3")

    assert db_session.scalar(select(func.count()).select_from(FundsHold)) == 1
    balances = service.balances(wallet.id)
    assert balances.available == Decimal("300.00")
    assert balances.held == Decimal("200.00")
