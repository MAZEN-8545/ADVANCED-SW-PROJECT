import inspect
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.accounts_wallet.adapter import WalletAdapter
from app.accounts_wallet.errors import (
    HoldNotFoundError,
    InvalidAmountError,
    WalletNotFoundError,
)
from app.accounts_wallet.models import FundsHold, LedgerEntry, LedgerEntryType
from app.accounts_wallet.service import WalletService, register_customer
from app.payment_processing.contracts import WalletPort


def _account_with_wallet(db_session, available: str = "100.00"):
    account, wallet = register_customer(
        db_session,
        phone_number="01000000200",
        display_name="Adapter Customer",
        password="CorrectHorse1!",
    )
    db_session.add(
        LedgerEntry(
            wallet_id=wallet.id,
            type=LedgerEntryType.TOP_UP,
            available_delta=Decimal(available),
            held_delta=Decimal("0.00"),
            reference="seed-top-up",
            description="Seed available balance",
        )
    )
    db_session.flush()
    return account, wallet


def test_adapter_matches_wallet_port_parameter_names():
    for name in ("lock_payer", "hold", "capture", "release", "credit_refund", "history"):
        port_parameters = list(inspect.signature(getattr(WalletPort, name)).parameters)
        adapter_parameters = list(inspect.signature(getattr(WalletAdapter, name)).parameters)
        assert adapter_parameters == port_parameters, name


def test_adapter_lock_payer_finds_wallet_and_rejects_unknown_account(db_session):
    account, _ = _account_with_wallet(db_session)
    adapter = WalletAdapter()

    adapter.lock_payer(db_session, account.id)

    with pytest.raises(WalletNotFoundError):
        adapter.lock_payer(db_session, uuid4())


def test_adapter_hold_returns_true_and_moves_funds(db_session):
    account, wallet = _account_with_wallet(db_session)
    adapter = WalletAdapter()
    reference = uuid4()

    assert adapter.hold(db_session, account.id, reference, Decimal("40.00")) is True

    balances = WalletService(db_session).balances(wallet.id)
    assert balances.available == Decimal("60.00")
    assert balances.held == Decimal("40.00")


def test_adapter_hold_returns_false_on_insufficient_funds(db_session):
    account, wallet = _account_with_wallet(db_session, "10.00")
    adapter = WalletAdapter()
    reference = uuid4()

    assert adapter.hold(db_session, account.id, reference, Decimal("40.00")) is False

    balances = WalletService(db_session).balances(wallet.id)
    assert balances.available == Decimal("10.00")
    assert balances.held == Decimal("0.00")
    assert db_session.scalar(select(func.count()).select_from(FundsHold)) == 0
    assert adapter.history(db_session, reference) == []


def test_adapter_hold_capture_refund_and_history(db_session):
    account, wallet = _account_with_wallet(db_session)
    adapter = WalletAdapter()
    reference = uuid4()

    assert adapter.hold(db_session, account.id, reference, Decimal("40.00")) is True
    adapter.capture(db_session, account.id, reference, Decimal("40.00"))
    adapter.credit_refund(db_session, account.id, reference, Decimal("40.00"), uuid4())

    balances = WalletService(db_session).balances(wallet.id)
    assert balances.available == Decimal("100.00")
    assert balances.held == Decimal("0.00")
    history = adapter.history(db_session, reference)
    assert {(entry["kind"], entry["available"], entry["held"]) for entry in history} == {
        ("HOLD", Decimal("-40.00"), Decimal("40.00")),
        ("CAPTURE", Decimal("0.00"), Decimal("-40.00")),
        ("REFUND", Decimal("40.00"), Decimal("0.00")),
    }


def test_adapter_release_restores_available_balance(db_session):
    account, wallet = _account_with_wallet(db_session)
    adapter = WalletAdapter()
    reference = uuid4()

    assert adapter.hold(db_session, account.id, reference, Decimal("40.00")) is True
    adapter.release(db_session, account.id, reference, Decimal("40.00"))

    balances = WalletService(db_session).balances(wallet.id)
    assert balances.available == Decimal("100.00")
    assert balances.held == Decimal("0.00")
    history = adapter.history(db_session, reference)
    assert {(entry["kind"], entry["available"], entry["held"]) for entry in history} == {
        ("HOLD", Decimal("-40.00"), Decimal("40.00")),
        ("RELEASE", Decimal("40.00"), Decimal("-40.00")),
    }


def test_adapter_propagates_meaningful_wallet_errors(db_session):
    account, _ = _account_with_wallet(db_session)
    adapter = WalletAdapter()

    with pytest.raises(HoldNotFoundError):
        adapter.capture(db_session, account.id, uuid4(), Decimal("10.00"))

    with pytest.raises(InvalidAmountError):
        adapter.hold(db_session, account.id, uuid4(), Decimal("0.00"))
