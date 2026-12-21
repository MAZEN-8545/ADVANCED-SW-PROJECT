"""Persistence and constraint tests for WalletTopUp (US-05/US-06 storage)."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.accounts_wallet.models import (
    LedgerEntry,
    LedgerEntryType,
    TopUpMethod,
    TopUpStatus,
    WalletTopUp,
)
from app.accounts_wallet.service import register_customer

FINGERPRINT = "a" * 64


def _wallet(db_session, phone: str):
    account, wallet = register_customer(
        db_session,
        phone_number=phone,
        display_name=f"Top Up {phone}",
        password="CorrectHorse1!",
    )
    return account, wallet


def _top_up(wallet, initiated_by_id, **overrides) -> WalletTopUp:
    values = {
        "wallet_id": wallet.id,
        "initiated_by_id": initiated_by_id,
        "amount": Decimal("500.00"),
        "method": TopUpMethod.SIMULATED_CARD,
        "reference": "topup-ref-1",
        "idempotency_key": "key-1",
        "request_fingerprint": FINGERPRINT,
    }
    values.update(overrides)
    return WalletTopUp(**values)


def test_top_up_persists_with_pending_defaults(db_session):
    account, wallet = _wallet(db_session, "01100000201")
    top_up = _top_up(wallet, account.id)

    db_session.add(top_up)
    db_session.flush()

    stored = db_session.scalar(select(WalletTopUp).where(WalletTopUp.id == top_up.id))
    assert stored is not None
    assert stored.status is TopUpStatus.PENDING
    assert stored.method is TopUpMethod.SIMULATED_CARD
    assert stored.amount == Decimal("500.00")
    assert stored.failure_reason is None
    assert stored.resolved_at is None
    assert stored.created_at is not None


def test_top_up_can_link_the_ledger_credit_and_complete(db_session):
    account, wallet = _wallet(db_session, "01100000202")
    entry = LedgerEntry(
        wallet_id=wallet.id,
        type=LedgerEntryType.TOP_UP,
        available_delta=Decimal("500.00"),
        held_delta=Decimal("0.00"),
        reference="topup-ref-2",
        description="Card top-up",
    )
    db_session.add(entry)
    db_session.flush()
    top_up = _top_up(
        wallet,
        account.id,
        reference="topup-ref-2",
        idempotency_key="key-2",
        status=TopUpStatus.COMPLETED,
        ledger_entry_id=entry.id,
        resolved_at=datetime.now(UTC),
    )
    db_session.add(top_up)
    db_session.flush()

    assert top_up.ledger_entry_id == entry.id
    assert top_up.status is TopUpStatus.COMPLETED


@pytest.mark.parametrize("amount", [Decimal("0.00"), Decimal("-1.00")])
def test_database_rejects_non_positive_top_up_amount(db_session, amount):
    account, wallet = _wallet(db_session, "01100000203")
    db_session.add(_top_up(wallet, account.id, amount=amount))

    with pytest.raises(IntegrityError):
        db_session.flush()


def test_idempotency_key_is_unique_per_wallet(db_session):
    account, wallet = _wallet(db_session, "01100000204")
    db_session.add(_top_up(wallet, account.id, reference="topup-ref-3", idempotency_key="same-key"))
    db_session.flush()

    db_session.add(
        _top_up(
            wallet,
            account.id,
            reference="topup-ref-4",
            idempotency_key="same-key",
        )
    )

    with pytest.raises(IntegrityError):
        db_session.flush()


def test_same_idempotency_key_is_allowed_for_a_different_wallet(db_session):
    first_account, first_wallet = _wallet(db_session, "01100000205")
    second_account, second_wallet = _wallet(db_session, "01100000206")
    db_session.add(
        _top_up(
            first_wallet,
            first_account.id,
            reference="topup-ref-5",
            idempotency_key="shared-key",
        )
    )
    db_session.add(
        _top_up(
            second_wallet,
            second_account.id,
            reference="topup-ref-6",
            idempotency_key="shared-key",
        )
    )
    db_session.flush()

    assert db_session.scalar(select(func.count()).select_from(WalletTopUp)) == 2


def test_reference_is_globally_unique(db_session):
    first_account, first_wallet = _wallet(db_session, "01100000207")
    second_account, second_wallet = _wallet(db_session, "01100000208")
    db_session.add(
        _top_up(first_wallet, first_account.id, reference="same-ref", idempotency_key="key-a")
    )
    db_session.flush()

    db_session.add(
        _top_up(
            second_wallet,
            second_account.id,
            reference="same-ref",
            idempotency_key="key-b",
        )
    )

    with pytest.raises(IntegrityError):
        db_session.flush()


def test_ledger_entry_link_is_unique(db_session):
    account, wallet = _wallet(db_session, "01100000209")
    entry = LedgerEntry(
        wallet_id=wallet.id,
        type=LedgerEntryType.TOP_UP,
        available_delta=Decimal("10.00"),
        held_delta=Decimal("0.00"),
        reference="topup-ref-7",
        description="Card top-up",
    )
    db_session.add(entry)
    db_session.flush()
    db_session.add(
        _top_up(
            wallet,
            account.id,
            reference="topup-ref-7",
            idempotency_key="key-7",
            ledger_entry_id=entry.id,
        )
    )
    db_session.flush()

    db_session.add(
        _top_up(
            wallet,
            account.id,
            reference="topup-ref-8",
            idempotency_key="key-8",
            ledger_entry_id=entry.id,
        )
    )

    with pytest.raises(IntegrityError):
        db_session.flush()
