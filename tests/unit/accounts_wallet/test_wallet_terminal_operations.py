from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.accounts_wallet.errors import (
    HoldAmountMismatchError,
    HoldNotFoundError,
    HoldStateError,
    InvalidAmountError,
)
from app.accounts_wallet.models import (
    FundsHold,
    HoldStatus,
    LedgerEntry,
    LedgerEntryType,
)
from app.accounts_wallet.service import WalletService, register_customer


def _wallet_with_available(db_session, amount: str = "500.00"):
    _, wallet = register_customer(
        db_session,
        phone_number="01000000100",
        display_name="Terminal Operation Customer",
        password="CorrectHorse1!",
    )
    db_session.add(
        LedgerEntry(
            wallet_id=wallet.id,
            type=LedgerEntryType.TOP_UP,
            available_delta=Decimal(amount),
            held_delta=Decimal("0.00"),
            reference="seed-top-up",
            description="Seed available balance",
        )
    )
    db_session.flush()
    return wallet


def _entries_for(db_session, reference: str):
    return db_session.scalars(select(LedgerEntry).where(LedgerEntry.reference == reference)).all()


def _count(db_session, reference: str, type_: LedgerEntryType) -> int:
    return db_session.scalar(
        select(func.count())
        .select_from(LedgerEntry)
        .where(LedgerEntry.reference == reference, LedgerEntry.type == type_)
    )


def test_capture_success_moves_held_money_out(db_session):
    wallet = _wallet_with_available(db_session)
    service = WalletService(db_session)
    hold = service.hold(wallet.id, Decimal("100.00"), "pay-capture")

    service.capture(wallet.id, Decimal("100.00"), "pay-capture")

    assert hold.status is HoldStatus.CAPTURED
    assert hold.resolved_at is not None
    balances = service.balances(wallet.id)
    assert balances.available == Decimal("400.00")
    assert balances.held == Decimal("0.00")
    assert _count(db_session, "pay-capture", LedgerEntryType.PAYMENT_CAPTURE) == 1


def test_release_success_returns_held_money_to_available(db_session):
    wallet = _wallet_with_available(db_session)
    service = WalletService(db_session)
    hold = service.hold(wallet.id, Decimal("100.00"), "pay-release")

    service.release(wallet.id, Decimal("100.00"), "pay-release")

    assert hold.status is HoldStatus.RELEASED
    assert hold.resolved_at is not None
    balances = service.balances(wallet.id)
    assert balances.available == Decimal("500.00")
    assert balances.held == Decimal("0.00")
    assert _count(db_session, "pay-release", LedgerEntryType.HOLD_RELEASE) == 1


def test_duplicate_capture_is_idempotent(db_session):
    wallet = _wallet_with_available(db_session)
    service = WalletService(db_session)
    service.hold(wallet.id, Decimal("100.00"), "pay-duplicate-capture")

    service.capture(wallet.id, Decimal("100.00"), "pay-duplicate-capture")
    service.capture(wallet.id, Decimal("100.00"), "pay-duplicate-capture")

    balances = service.balances(wallet.id)
    assert balances.available == Decimal("400.00")
    assert balances.held == Decimal("0.00")
    assert _count(db_session, "pay-duplicate-capture", LedgerEntryType.PAYMENT_CAPTURE) == 1


def test_duplicate_release_is_idempotent(db_session):
    wallet = _wallet_with_available(db_session)
    service = WalletService(db_session)
    service.hold(wallet.id, Decimal("100.00"), "pay-duplicate-release")

    service.release(wallet.id, Decimal("100.00"), "pay-duplicate-release")
    service.release(wallet.id, Decimal("100.00"), "pay-duplicate-release")

    balances = service.balances(wallet.id)
    assert balances.available == Decimal("500.00")
    assert balances.held == Decimal("0.00")
    assert _count(db_session, "pay-duplicate-release", LedgerEntryType.HOLD_RELEASE) == 1


def test_capture_after_release_is_rejected(db_session):
    wallet = _wallet_with_available(db_session)
    service = WalletService(db_session)
    service.hold(wallet.id, Decimal("100.00"), "pay-capture-after-release")
    service.release(wallet.id, Decimal("100.00"), "pay-capture-after-release")

    with pytest.raises(HoldStateError):
        service.capture(wallet.id, Decimal("100.00"), "pay-capture-after-release")

    assert _count(db_session, "pay-capture-after-release", LedgerEntryType.PAYMENT_CAPTURE) == 0


def test_release_after_capture_is_rejected(db_session):
    wallet = _wallet_with_available(db_session)
    service = WalletService(db_session)
    service.hold(wallet.id, Decimal("100.00"), "pay-release-after-capture")
    service.capture(wallet.id, Decimal("100.00"), "pay-release-after-capture")

    with pytest.raises(HoldStateError):
        service.release(wallet.id, Decimal("100.00"), "pay-release-after-capture")

    assert _count(db_session, "pay-release-after-capture", LedgerEntryType.HOLD_RELEASE) == 0


def test_refund_credits_available_balance(db_session):
    wallet = _wallet_with_available(db_session)
    service = WalletService(db_session)
    approved_by = uuid4()
    service.hold(wallet.id, Decimal("100.00"), "pay-refund")
    service.capture(wallet.id, Decimal("100.00"), "pay-refund")

    service.credit_refund(wallet.id, Decimal("100.00"), "pay-refund", approved_by)

    balances = service.balances(wallet.id)
    assert balances.available == Decimal("500.00")
    assert balances.held == Decimal("0.00")
    refund = db_session.scalar(
        select(LedgerEntry).where(
            LedgerEntry.reference == "pay-refund",
            LedgerEntry.type == LedgerEntryType.REFUND,
        )
    )
    assert refund is not None
    assert refund.available_delta == Decimal("100.00")
    assert refund.held_delta == Decimal("0.00")
    assert str(approved_by) in refund.description


def test_duplicate_refund_is_idempotent(db_session):
    wallet = _wallet_with_available(db_session)
    service = WalletService(db_session)
    approved_by = uuid4()
    service.hold(wallet.id, Decimal("100.00"), "pay-duplicate-refund")
    service.capture(wallet.id, Decimal("100.00"), "pay-duplicate-refund")

    service.credit_refund(wallet.id, Decimal("100.00"), "pay-duplicate-refund", approved_by)
    service.credit_refund(wallet.id, Decimal("100.00"), "pay-duplicate-refund", approved_by)

    balances = service.balances(wallet.id)
    assert balances.available == Decimal("500.00")
    assert balances.held == Decimal("0.00")
    assert _count(db_session, "pay-duplicate-refund", LedgerEntryType.REFUND) == 1


def test_refund_before_capture_is_rejected(db_session):
    wallet = _wallet_with_available(db_session)
    service = WalletService(db_session)
    service.hold(wallet.id, Decimal("100.00"), "pay-refund-before-capture")

    with pytest.raises(HoldStateError):
        service.credit_refund(
            wallet.id,
            Decimal("100.00"),
            "pay-refund-before-capture",
            uuid4(),
        )

    assert _count(db_session, "pay-refund-before-capture", LedgerEntryType.REFUND) == 0


@pytest.mark.parametrize("operation", ["capture", "release", "credit_refund"])
def test_terminal_operation_without_hold_is_rejected(db_session, operation):
    wallet = _wallet_with_available(db_session)
    service = WalletService(db_session)
    reference = "pay-missing-hold"

    with pytest.raises(HoldNotFoundError):
        if operation == "credit_refund":
            service.credit_refund(wallet.id, Decimal("10.00"), reference, uuid4())
        else:
            getattr(service, operation)(wallet.id, Decimal("10.00"), reference)


@pytest.mark.parametrize("operation", ["capture", "release"])
def test_wrong_amount_terminal_operation_is_rejected(db_session, operation):
    wallet = _wallet_with_available(db_session)
    service = WalletService(db_session)
    reference = "pay-wrong-amount"
    service.hold(wallet.id, Decimal("100.00"), reference)

    with pytest.raises(HoldAmountMismatchError):
        getattr(service, operation)(wallet.id, Decimal("99.99"), reference)

    assert service.balances(wallet.id).held == Decimal("100.00")


def test_wrong_amount_refund_is_rejected(db_session):
    wallet = _wallet_with_available(db_session)
    service = WalletService(db_session)
    reference = "pay-wrong-refund-amount"
    service.hold(wallet.id, Decimal("100.00"), reference)
    service.capture(wallet.id, Decimal("100.00"), reference)

    with pytest.raises(HoldAmountMismatchError):
        service.credit_refund(wallet.id, Decimal("99.99"), reference, uuid4())

    assert _count(db_session, reference, LedgerEntryType.REFUND) == 0


@pytest.mark.parametrize("operation", ["capture", "release", "credit_refund"])
def test_terminal_operation_rejects_non_positive_amount(db_session, operation):
    wallet = _wallet_with_available(db_session)
    service = WalletService(db_session)
    reference = "pay-invalid-amount"
    service.hold(wallet.id, Decimal("100.00"), reference)
    if operation == "credit_refund":
        service.capture(wallet.id, Decimal("100.00"), reference)

    with pytest.raises(InvalidAmountError):
        if operation == "credit_refund":
            service.credit_refund(wallet.id, Decimal("0.00"), reference, uuid4())
        else:
            getattr(service, operation)(wallet.id, Decimal("0.00"), reference)


def test_history_returns_ledger_entries_for_reference(db_session):
    wallet = _wallet_with_available(db_session)
    service = WalletService(db_session)
    reference = "pay-history"
    service.hold(wallet.id, Decimal("100.00"), reference)
    service.capture(wallet.id, Decimal("100.00"), reference)
    service.credit_refund(wallet.id, Decimal("100.00"), reference, uuid4())

    entries = service.history(reference)

    assert {entry.type for entry in entries} == {
        LedgerEntryType.PAYMENT_HOLD,
        LedgerEntryType.PAYMENT_CAPTURE,
        LedgerEntryType.REFUND,
    }
    assert all(entry.reference == reference for entry in entries)
    assert service.history("no-such-reference") == []


def test_terminal_operation_does_not_commit(db_session):
    wallet = _wallet_with_available(db_session)
    service = WalletService(db_session)
    reference = "pay-no-commit"
    service.hold(wallet.id, Decimal("100.00"), reference)
    service.capture(wallet.id, Decimal("100.00"), reference)

    db_session.rollback()

    assert db_session.scalar(select(func.count()).select_from(FundsHold)) == 0
    assert _entries_for(db_session, reference) == []
