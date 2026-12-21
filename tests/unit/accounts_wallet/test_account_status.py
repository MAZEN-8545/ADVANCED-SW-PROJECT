"""Account status and A24 blocked-account rules."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.accounts_wallet.errors import AccountBlockedError, AccountNotFoundError
from app.accounts_wallet.models import Account, AccountStatus
from app.accounts_wallet.service import (
    block_account,
    ensure_account_can_top_up,
    register_customer,
    unblock_account,
)


def _customer(db_session, phone: str = "01200000001"):
    account, _ = register_customer(
        db_session,
        phone_number=phone,
        display_name="Status Customer",
        password="CorrectHorse1!",
    )
    db_session.flush()
    return account


def test_active_account_is_not_blocked(db_session):
    account = _customer(db_session)

    assert account.is_blocked_at(datetime.now(UTC)) is False


def test_status_blocked_account_is_blocked_without_an_expiry(db_session):
    account = _customer(db_session)
    account.status = AccountStatus.BLOCKED
    db_session.flush()

    assert account.is_blocked_at(datetime.now(UTC)) is True


def test_future_blocked_until_blocks_and_past_blocked_until_expires(db_session):
    account = _customer(db_session)
    now = datetime.now(UTC)
    account.blocked_until = now + timedelta(minutes=10)
    db_session.flush()
    assert account.is_blocked_at(now) is True

    account.blocked_until = now - timedelta(minutes=1)
    db_session.flush()
    assert account.is_blocked_at(now) is False


def test_is_blocked_at_handles_sqlite_naive_datetimes(db_session):
    account = _customer(db_session)
    account.blocked_until = datetime.now(UTC) + timedelta(minutes=10)
    db_session.flush()
    account_id = account.id
    db_session.expire(account)

    reloaded = db_session.scalar(select(Account).where(Account.id == account_id))

    assert reloaded.blocked_until is not None
    assert reloaded.blocked_until.tzinfo is None  # SQLite drops timezone information
    assert reloaded.is_blocked_at(datetime.now(UTC)) is True


def test_block_account_sets_status_reason_and_expiry(db_session):
    account = _customer(db_session)
    until = datetime.now(UTC) + timedelta(minutes=10)

    blocked = block_account(
        db_session,
        account.id,
        reason="suspected fraud",
        blocked_until=until,
    )

    assert blocked.status is AccountStatus.BLOCKED
    assert blocked.block_reason == "suspected fraud"
    assert blocked.is_blocked_at(datetime.now(UTC)) is True


def test_unblock_account_clears_status_reason_and_expiry(db_session):
    account = _customer(db_session)
    block_account(db_session, account.id, reason="suspected fraud")

    unblocked = unblock_account(db_session, account.id)

    assert unblocked.status is AccountStatus.ACTIVE
    assert unblocked.block_reason is None
    assert unblocked.blocked_until is None
    assert unblocked.is_blocked_at(datetime.now(UTC)) is False


def test_blocking_an_unknown_account_raises_not_found(db_session):
    from uuid import uuid4

    with pytest.raises(AccountNotFoundError, match="account not found"):
        block_account(db_session, uuid4(), reason="unknown")


def test_ensure_account_can_top_up_rejects_blocked_account(db_session):
    account = _customer(db_session)
    block_account(db_session, account.id, reason="suspected fraud")

    with pytest.raises(AccountBlockedError, match="account blocked"):
        ensure_account_can_top_up(account)


def test_ensure_account_can_top_up_allows_expired_block(db_session):
    account = _customer(db_session)
    account.blocked_until = datetime.now(UTC) - timedelta(minutes=1)
    db_session.flush()

    ensure_account_can_top_up(account)


def test_ensure_account_can_top_up_allows_active_account(db_session):
    account = _customer(db_session)

    ensure_account_can_top_up(account)
