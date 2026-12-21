"""US-26: support block/unblock service contract and temporary-block expiry."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import event, select

from app.accounts_wallet.errors import (
    AccountBlockedError,
    AccountNotFoundError,
    WalletError,
)
from app.accounts_wallet.models import AccountStatus, Customer
from app.accounts_wallet.service import (
    block_account,
    ensure_account_can_top_up,
    register_customer,
    unblock_account,
)
from app.shared.audit import AuditEntry

BLOCK_ACTION = "ACCOUNT_BLOCKED"
UNBLOCK_ACTION = "ACCOUNT_UNBLOCKED"


def _seed_customer(db_session, phone: str = "01200000201"):
    account, _wallet = register_customer(
        db_session,
        phone_number=phone,
        display_name="Blocking Customer",
        password="CorrectHorse1!",
    )
    db_session.flush()
    return account


def _entries(session, action: str) -> list[AuditEntry]:
    return list(
        session.scalars(
            select(AuditEntry).where(AuditEntry.action == action).order_by(AuditEntry.id)
        )
    )


def test_temporary_block_expires_without_manual_unblock(db_session):
    account = _seed_customer(db_session)
    now = datetime.now(UTC)
    until = now + timedelta(minutes=10)

    blocked = block_account(
        db_session,
        account.id,
        reason="velocity threshold",
        blocked_until=until,
        actor_id=uuid4(),
        actor_role="support",
    )

    assert blocked.is_blocked_at(now) is True
    assert blocked.is_blocked_at(until) is False
    assert blocked.is_blocked_at(until + timedelta(seconds=1)) is False
    ensure_account_can_top_up(blocked, at=until + timedelta(seconds=1))


def test_permanent_block_remains_effective_without_expiry(db_session):
    account = _seed_customer(db_session)
    block_account(db_session, account.id, reason="suspected fraud")

    assert account.blocked_until is None
    assert account.is_blocked_at(datetime.now(UTC) + timedelta(days=365)) is True
    with pytest.raises(AccountBlockedError, match="account blocked"):
        ensure_account_can_top_up(account, at=datetime.now(UTC) + timedelta(days=365))


def test_block_account_trims_reason_and_audits_the_authenticated_actor(db_session):
    account = _seed_customer(db_session)
    staff = uuid4()

    blocked = block_account(
        db_session,
        account.id,
        reason="  suspected fraud  ",
        actor_id=staff,
        actor_role="support",
    )

    assert blocked.status is AccountStatus.BLOCKED
    assert blocked.block_reason == "suspected fraud"
    assert blocked.blocked_until is None
    (entry,) = _entries(db_session, BLOCK_ACTION)
    assert entry.actor_id == staff
    assert entry.actor_role == "support"
    assert entry.object_type == "account"
    assert entry.object_id == str(account.id)
    assert entry.reason == "suspected fraud"
    assert entry.details == {"blocked_until": None}


def test_temporary_block_records_expiry_in_audit_details(db_session):
    account = _seed_customer(db_session)
    staff = uuid4()
    until = datetime.now(UTC) + timedelta(minutes=10)

    block_account(
        db_session,
        account.id,
        reason="suspected fraud",
        blocked_until=until,
        actor_id=staff,
        actor_role="admin",
    )

    (entry,) = _entries(db_session, BLOCK_ACTION)
    assert entry.actor_id == staff
    assert entry.actor_role == "admin"
    assert entry.details == {"blocked_until": until.isoformat()}


@pytest.mark.parametrize(
    "reason",
    ["", "   ", "x" * 201],
    ids=["empty", "whitespace", "too-long"],
)
def test_block_account_rejects_invalid_reason_without_mutation_or_audit(db_session, reason):
    account = _seed_customer(db_session)

    with pytest.raises(WalletError, match="block reason"):
        block_account(
            db_session,
            account.id,
            reason=reason,
            actor_id=uuid4(),
            actor_role="support",
        )

    assert account.status is AccountStatus.ACTIVE
    assert account.block_reason is None
    assert account.blocked_until is None
    assert _entries(db_session, BLOCK_ACTION) == []


def test_block_account_accepts_a_trimmed_reason_at_the_column_limit(db_session):
    account = _seed_customer(db_session)
    reason = "x" * 200

    blocked = block_account(
        db_session,
        account.id,
        reason=f"  {reason}  ",
        actor_id=uuid4(),
        actor_role="support",
    )

    assert blocked.block_reason == reason


@pytest.mark.parametrize(
    "blocked_until",
    [
        datetime.now(UTC) - timedelta(minutes=1),
        (datetime.now(UTC) + timedelta(minutes=10)).replace(tzinfo=None),
    ],
    ids=["past", "naive"],
)
def test_block_account_rejects_invalid_expiry_without_mutation_or_audit(db_session, blocked_until):
    account = _seed_customer(db_session)

    with pytest.raises(WalletError, match="blocked_until"):
        block_account(
            db_session,
            account.id,
            reason="suspected fraud",
            blocked_until=blocked_until,
            actor_id=uuid4(),
            actor_role="support",
        )

    assert account.status is AccountStatus.ACTIVE
    assert account.block_reason is None
    assert account.blocked_until is None
    assert _entries(db_session, BLOCK_ACTION) == []


def test_block_account_rejects_unknown_account_without_audit(db_session):
    with pytest.raises(AccountNotFoundError, match="account not found"):
        block_account(
            db_session,
            uuid4(),
            reason="suspected fraud",
            actor_id=uuid4(),
            actor_role="support",
        )

    assert _entries(db_session, BLOCK_ACTION) == []


def test_repeated_block_is_rejected_without_overwrite_or_duplicate_audit(db_session):
    account = _seed_customer(db_session)
    first_staff = uuid4()
    until = datetime.now(UTC) + timedelta(minutes=10)
    block_account(
        db_session,
        account.id,
        reason="first reason",
        blocked_until=until,
        actor_id=first_staff,
        actor_role="support",
    )

    with pytest.raises(WalletError, match="already blocked"):
        block_account(
            db_session,
            account.id,
            reason="second reason",
            actor_id=uuid4(),
            actor_role="admin",
        )

    assert account.block_reason == "first reason"
    assert account.blocked_until is not None
    entries = _entries(db_session, BLOCK_ACTION)
    assert len(entries) == 1
    assert entries[0].reason == "first reason"
    assert entries[0].actor_id == first_staff


def test_expired_temporary_block_can_be_replaced_by_a_new_block(db_session):
    account = _seed_customer(db_session)
    now = datetime.now(UTC)
    block_account(
        db_session,
        account.id,
        reason="old velocity block",
        blocked_until=now + timedelta(minutes=10),
        actor_id=uuid4(),
        actor_role="system",
    )
    account.blocked_until = now - timedelta(minutes=1)
    db_session.flush()
    assert account.is_blocked_at(now) is False

    staff = uuid4()
    blocked = block_account(
        db_session,
        account.id,
        reason="new support block",
        blocked_until=now + timedelta(hours=1),
        actor_id=staff,
        actor_role="support",
    )

    assert blocked.block_reason == "new support block"
    entries = _entries(db_session, BLOCK_ACTION)
    assert len(entries) == 2
    assert entries[-1].reason == "new support block"
    assert entries[-1].actor_id == staff


def test_unblock_account_clears_block_and_audits_the_authenticated_actor(db_session):
    account = _seed_customer(db_session)
    block_account(
        db_session,
        account.id,
        reason="suspected fraud",
        blocked_until=datetime.now(UTC) + timedelta(minutes=10),
        actor_id=uuid4(),
        actor_role="support",
    )
    staff = uuid4()

    unblocked = unblock_account(
        db_session,
        account.id,
        actor_id=staff,
        actor_role="admin",
    )

    assert unblocked.status is AccountStatus.ACTIVE
    assert unblocked.block_reason is None
    assert unblocked.blocked_until is None
    assert unblocked.is_blocked_at(datetime.now(UTC)) is False
    (entry,) = _entries(db_session, UNBLOCK_ACTION)
    assert entry.actor_id == staff
    assert entry.actor_role == "admin"
    assert entry.object_type == "account"
    assert entry.object_id == str(account.id)
    assert entry.reason is None
    assert entry.details == {"previous_reason": "suspected fraud"}


def test_unblock_account_rejects_an_active_account_without_audit(db_session):
    account = _seed_customer(db_session)

    with pytest.raises(WalletError, match="not blocked"):
        unblock_account(
            db_session,
            account.id,
            actor_id=uuid4(),
            actor_role="support",
        )

    assert account.status is AccountStatus.ACTIVE
    assert _entries(db_session, UNBLOCK_ACTION) == []


def test_unblock_account_rejects_unknown_account_without_audit(db_session):
    with pytest.raises(AccountNotFoundError, match="account not found"):
        unblock_account(
            db_session,
            uuid4(),
            actor_id=uuid4(),
            actor_role="support",
        )

    assert _entries(db_session, UNBLOCK_ACTION) == []


def test_repeated_unblock_is_rejected_without_duplicate_audit(db_session):
    account = _seed_customer(db_session)
    block_account(
        db_session,
        account.id,
        reason="suspected fraud",
        actor_id=uuid4(),
        actor_role="support",
    )
    unblock_account(
        db_session,
        account.id,
        actor_id=uuid4(),
        actor_role="support",
    )

    with pytest.raises(WalletError, match="not blocked"):
        unblock_account(
            db_session,
            account.id,
            actor_id=uuid4(),
            actor_role="support",
        )

    assert account.status is AccountStatus.ACTIVE
    assert len(_entries(db_session, UNBLOCK_ACTION)) == 1


def test_unblock_account_rejects_an_expired_temporary_block(db_session):
    account = _seed_customer(db_session)
    now = datetime.now(UTC)
    block_account(
        db_session,
        account.id,
        reason="velocity threshold",
        blocked_until=now + timedelta(minutes=10),
        actor_id=uuid4(),
        actor_role="system",
    )
    account.blocked_until = now - timedelta(minutes=1)
    db_session.flush()

    with pytest.raises(WalletError, match="not blocked"):
        unblock_account(
            db_session,
            account.id,
            actor_id=uuid4(),
            actor_role="support",
        )

    assert _entries(db_session, UNBLOCK_ACTION) == []


@pytest.mark.parametrize("operation", ["block", "unblock"])
def test_blocking_services_do_not_commit_or_rollback(db_session, operation):
    account = _seed_customer(db_session)
    if operation == "unblock":
        block_account(
            db_session,
            account.id,
            reason="suspected fraud",
            actor_id=uuid4(),
            actor_role="support",
        )
    events: list[str] = []

    def on_commit(_session):
        events.append("commit")

    def on_rollback(_session):
        events.append("rollback")

    event.listen(db_session, "after_commit", on_commit)
    event.listen(db_session, "after_rollback", on_rollback)
    try:
        if operation == "block":
            block_account(
                db_session,
                account.id,
                reason="suspected fraud",
                actor_id=uuid4(),
                actor_role="support",
            )
        else:
            unblock_account(
                db_session,
                account.id,
                actor_id=uuid4(),
                actor_role="support",
            )

        assert events == []
        assert db_session.in_transaction()
    finally:
        event.remove(db_session, "after_commit", on_commit)
        event.remove(db_session, "after_rollback", on_rollback)


def test_caller_rollback_reverts_block_state_and_audit_entry(db_session):
    account = _seed_customer(db_session)
    account_id = account.id
    db_session.commit()

    block_account(
        db_session,
        account_id,
        reason="suspected fraud",
        actor_id=uuid4(),
        actor_role="support",
    )
    assert len(_entries(db_session, BLOCK_ACTION)) == 1

    db_session.rollback()

    reloaded = db_session.get(Customer, account_id)
    assert reloaded is not None
    assert reloaded.status is AccountStatus.ACTIVE
    assert reloaded.block_reason is None
    assert reloaded.blocked_until is None
    assert _entries(db_session, BLOCK_ACTION) == []


def test_caller_rollback_reverts_unblock_state_and_audit_entry(db_session):
    account = _seed_customer(db_session)
    account_id = account.id
    block_account(
        db_session,
        account_id,
        reason="suspected fraud",
        actor_id=uuid4(),
        actor_role="support",
    )
    db_session.commit()

    unblock_account(
        db_session,
        account_id,
        actor_id=uuid4(),
        actor_role="support",
    )
    assert len(_entries(db_session, UNBLOCK_ACTION)) == 1

    db_session.rollback()

    reloaded = db_session.get(Customer, account_id)
    assert reloaded is not None
    assert reloaded.status is AccountStatus.BLOCKED
    assert reloaded.block_reason == "suspected fraud"
    assert _entries(db_session, UNBLOCK_ACTION) == []
    assert len(_entries(db_session, BLOCK_ACTION)) == 1
