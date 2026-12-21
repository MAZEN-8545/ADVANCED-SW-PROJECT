"""US-02: customer verification-level upgrade service contract.

These tests define the Accounts & Wallet-owned transition only. Daily-limit
enforcement remains owned by Fraud Checks and observes the persisted level on the
next payment.
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import event, select

from app.accounts_wallet import service as wallet_service
from app.accounts_wallet.errors import (
    AccountBlockedError,
    AccountNotFoundError,
    WalletError,
)
from app.accounts_wallet.models import (
    Customer,
    Platform,
    VerificationLevel,
)
from app.accounts_wallet.service import block_account, register_agent, register_customer
from app.shared.audit import AuditEntry

UPGRADE_ACTION = "ACCOUNT_VERIFICATION_UPGRADED"


def _entries(session, action=UPGRADE_ACTION):
    return list(
        session.scalars(
            select(AuditEntry).where(AuditEntry.action == action).order_by(AuditEntry.id)
        )
    )


def _request(session, account_id, outcome):
    return wallet_service.request_verification_upgrade(
        session,
        account_id,
        simulated_outcome=outcome,
    )


def _seed_customer(session, phone="01000000301"):
    customer, _wallet = register_customer(
        session,
        phone_number=phone,
        display_name="Verify Customer",
        password="CorrectHorse1!",
    )
    session.flush()
    return customer


def test_approved_request_upgrades_basic_customer_to_verified(db_session):
    customer = _seed_customer(db_session)

    result = _request(db_session, customer.id, "approved")

    assert result.outcome == "approved"
    assert result.reason is None
    assert result.account.id == customer.id
    assert result.account.verification_level is VerificationLevel.VERIFIED
    assert customer.verification_level is VerificationLevel.VERIFIED


def test_approved_request_writes_exactly_one_upgrade_audit_entry(db_session):
    customer = _seed_customer(db_session)

    _request(db_session, customer.id, "approved")

    entries = _entries(db_session)
    assert len(entries) == 1
    entry = entries[0]
    assert entry.actor_id == customer.id
    assert entry.actor_role == "customer"
    assert entry.object_type == "account"
    assert entry.object_id == str(customer.id)
    assert entry.details["previous_level"] == "BASIC"
    assert entry.details["new_level"] == "VERIFIED"


def test_rejected_request_leaves_customer_basic(db_session):
    customer = _seed_customer(db_session)

    result = _request(db_session, customer.id, "rejected")

    assert result.outcome == "rejected"
    assert result.account.id == customer.id
    assert result.account.verification_level is VerificationLevel.BASIC
    assert customer.verification_level is VerificationLevel.BASIC


def test_rejected_request_returns_a_meaningful_reason(db_session):
    customer = _seed_customer(db_session)

    result = _request(db_session, customer.id, "rejected")

    assert isinstance(result.reason, str)
    assert "simulated" in result.reason.lower()
    assert "reject" in result.reason.lower()


def test_rejected_request_writes_no_upgrade_audit_entry(db_session):
    customer = _seed_customer(db_session)

    _request(db_session, customer.id, "rejected")

    assert _entries(db_session) == []


def test_already_verified_request_is_idempotent_without_new_audit(db_session):
    customer = _seed_customer(db_session)
    customer.verification_level = VerificationLevel.VERIFIED
    db_session.flush()

    result = _request(db_session, customer.id, "approved")

    assert result.outcome == "approved"
    assert result.reason is None
    assert result.account.verification_level is VerificationLevel.VERIFIED
    assert customer.verification_level is VerificationLevel.VERIFIED
    assert _entries(db_session) == []


def test_already_verified_customer_gets_approved_success_even_for_rejected_outcome(db_session):
    customer = _seed_customer(db_session)
    customer.verification_level = VerificationLevel.VERIFIED
    db_session.flush()

    result = _request(db_session, customer.id, "rejected")

    assert result.outcome == "approved"
    assert result.reason is None
    assert result.account.verification_level is VerificationLevel.VERIFIED
    assert customer.verification_level is VerificationLevel.VERIFIED
    assert _entries(db_session) == []


def test_blocked_customer_is_rejected_without_mutation_or_upgrade_audit(db_session):
    customer = _seed_customer(db_session)
    block_account(db_session, customer.id, reason="suspected fraud")

    with pytest.raises(AccountBlockedError, match="account blocked"):
        _request(db_session, customer.id, "approved")

    assert customer.verification_level is VerificationLevel.BASIC
    assert _entries(db_session) == []


def test_future_temporary_block_prevents_upgrade_without_mutation_or_audit(db_session):
    customer = _seed_customer(db_session)
    customer.blocked_until = datetime.now(UTC) + timedelta(minutes=10)
    db_session.flush()

    with pytest.raises(AccountBlockedError, match="account blocked"):
        _request(db_session, customer.id, "approved")

    assert customer.verification_level is VerificationLevel.BASIC
    assert _entries(db_session) == []


def test_expired_temporary_block_allows_upgrade(db_session):
    customer = _seed_customer(db_session)
    customer.blocked_until = datetime.now(UTC) - timedelta(minutes=1)
    db_session.flush()

    result = _request(db_session, customer.id, "approved")

    assert result.outcome == "approved"
    assert result.account.verification_level is VerificationLevel.VERIFIED
    assert len(_entries(db_session)) == 1


def test_unknown_account_raises_not_found_without_audit(db_session):
    with pytest.raises(AccountNotFoundError, match="account not found"):
        _request(db_session, uuid4(), "approved")

    assert _entries(db_session) == []


def test_invalid_simulated_outcome_is_rejected_without_mutation(db_session):
    customer = _seed_customer(db_session)

    with pytest.raises(WalletError, match="invalid simulated verification outcome"):
        _request(db_session, customer.id, "maybe")

    assert customer.verification_level is VerificationLevel.BASIC
    assert _entries(db_session) == []


def test_service_does_not_commit_or_rollback(db_session):
    events: list[str] = []

    def on_commit(_session):
        events.append("commit")

    def on_rollback(_session):
        events.append("rollback")

    customer = _seed_customer(db_session)
    event.listen(db_session, "after_commit", on_commit)
    event.listen(db_session, "after_rollback", on_rollback)
    try:
        _request(db_session, customer.id, "approved")

        assert events == []
        assert db_session.in_transaction()
    finally:
        event.remove(db_session, "after_commit", on_commit)
        event.remove(db_session, "after_rollback", on_rollback)


def test_caller_rollback_reverts_level_change_and_audit_entry(db_session):
    customer = _seed_customer(db_session)
    customer_id = customer.id
    db_session.commit()

    _request(db_session, customer_id, "approved")
    assert len(_entries(db_session)) == 1

    db_session.rollback()

    reloaded = db_session.get(Customer, customer_id)
    assert reloaded is not None
    assert reloaded.verification_level is VerificationLevel.BASIC
    assert _entries(db_session) == []


def test_agent_account_cannot_be_upgraded_through_customer_flow(db_session):
    agent, _wallet = register_agent(
        db_session,
        phone_number="01000000302",
        display_name="Shop Agent",
        terminal_code="AG-US02",
        shop_name="Shop",
        shop_address="1 Market Street",
        password="CorrectHorse1!",
    )

    with pytest.raises(WalletError, match="only customers"):
        _request(db_session, agent.id, "approved")

    assert agent.verification_level is VerificationLevel.VERIFIED
    assert _entries(db_session) == []


def test_platform_account_cannot_be_upgraded_through_customer_flow(db_session):
    platform = Platform(
        display_name="PayLink Platform",
        verification_level=VerificationLevel.BASIC,
    )
    db_session.add(platform)
    db_session.flush()

    with pytest.raises(WalletError, match="only customers"):
        _request(db_session, platform.id, "approved")

    assert platform.verification_level is VerificationLevel.BASIC
    assert _entries(db_session) == []
