"""US-30: audit rows for Accounts & Wallet (Mokhtar) money and admin actions."""

from decimal import Decimal
from uuid import uuid4

from sqlalchemy import select

from app.accounts_wallet.models import LedgerEntry, LedgerEntryType, TopUpStatus
from app.accounts_wallet.service import (
    WalletService,
    block_account,
    register_agent,
    register_customer,
    unblock_account,
)
from app.shared.audit import AuditEntry


def _entries(session, action: str) -> list[AuditEntry]:
    return list(
        session.scalars(
            select(AuditEntry).where(AuditEntry.action == action).order_by(AuditEntry.id)
        )
    )


def _seed_wallet(session, wallet, amount: str) -> None:
    session.add(
        LedgerEntry(
            wallet_id=wallet.id,
            type=LedgerEntryType.TOP_UP,
            available_delta=Decimal(amount),
            held_delta=Decimal("0.00"),
            reference=f"seed-{uuid4().hex[:8]}",
            description="Seed wallet",
        )
    )
    session.flush()


def test_registration_is_audited(db_session):
    customer, _wallet = register_customer(
        db_session,
        phone_number="01000000001",
        display_name="New Customer",
        password="CorrectHorse1!",
    )

    (entry,) = _entries(db_session, "ACCOUNT_REGISTERED")
    assert entry.actor_id == customer.id
    assert entry.actor_role == "customer"
    assert entry.object_type == "account"
    assert entry.object_id == str(customer.id)
    assert entry.details["kind"] == "CUSTOMER"


def test_agent_creation_records_the_admin_actor(db_session):
    admin = uuid4()
    agent, _wallet = register_agent(
        db_session,
        phone_number="01000000002",
        display_name="Shop Agent",
        terminal_code=f"AG-{uuid4().hex[:8]}",
        shop_name="Shop",
        shop_address="1 Market Street",
        actor_id=admin,
        actor_role="admin",
        password="CorrectHorse1!",
    )

    (entry,) = _entries(db_session, "AGENT_CREATED")
    assert entry.actor_id == admin
    assert entry.actor_role == "admin"
    assert entry.object_id == str(agent.id)
    assert entry.details["terminal_code"] == agent.terminal_code


def test_block_and_unblock_are_audited_with_reason(db_session):
    customer, _wallet = register_customer(
        db_session,
        phone_number="01000000003",
        display_name="Blocked Customer",
        password="CorrectHorse1!",
    )
    staff = uuid4()

    block_account(
        db_session,
        customer.id,
        reason="suspected fraud",
        actor_id=staff,
        actor_role="support",
    )
    (blocked,) = _entries(db_session, "ACCOUNT_BLOCKED")
    assert blocked.actor_id == staff
    assert blocked.actor_role == "support"
    assert blocked.reason == "suspected fraud"

    unblock_account(db_session, customer.id, actor_id=staff, actor_role="support")
    (unblocked,) = _entries(db_session, "ACCOUNT_UNBLOCKED")
    assert unblocked.details["previous_reason"] == "suspected fraud"


def test_card_top_up_is_audited_once_per_idempotency_key(db_session):
    customer, _wallet = register_customer(
        db_session,
        phone_number="01000000004",
        display_name="Card Customer",
        password="CorrectHorse1!",
    )
    service = WalletService(db_session)

    top_up = service.top_up_by_card(
        customer.id,
        amount=Decimal("100.00"),
        card_token="ok-card",
        idempotency_key="card-key",
        actor_id=customer.id,
        actor_role="customer",
    )
    assert top_up.status is TopUpStatus.COMPLETED
    (entry,) = _entries(db_session, "WALLET_TOP_UP_CARD")
    assert entry.actor_id == customer.id
    assert entry.object_id == str(top_up.id)
    assert entry.details["status"] == "COMPLETED"
    assert entry.details["amount"] == "100.00"

    replay = service.top_up_by_card(
        customer.id,
        amount=Decimal("100.00"),
        card_token="ok-card",
        idempotency_key="card-key",
        actor_id=customer.id,
        actor_role="customer",
    )
    assert replay.id == top_up.id
    assert len(_entries(db_session, "WALLET_TOP_UP_CARD")) == 1


def test_declined_card_top_up_is_audited_without_credit(db_session):
    customer, _wallet = register_customer(
        db_session,
        phone_number="01000000005",
        display_name="Declined Customer",
        password="CorrectHorse1!",
    )
    service = WalletService(db_session)

    top_up = service.top_up_by_card(
        customer.id,
        amount=Decimal("100.00"),
        card_token="declined-card",
        idempotency_key="declined-key",
        actor_id=customer.id,
        actor_role="customer",
    )
    assert top_up.status is TopUpStatus.FAILED
    (entry,) = _entries(db_session, "WALLET_TOP_UP_CARD")
    assert entry.reason == "card declined"
    assert entry.details["status"] == "FAILED"


def test_agent_cash_top_up_is_audited(db_session):
    agent, agent_wallet = register_agent(
        db_session,
        phone_number="01000000006",
        display_name="Cash Agent",
        terminal_code=f"AG-{uuid4().hex[:8]}",
        shop_name="Shop",
        shop_address="1 Market Street",
        password="CorrectHorse1!",
    )
    customer, _customer_wallet = register_customer(
        db_session,
        phone_number="01000000007",
        display_name="Cash Customer",
        password="CorrectHorse1!",
    )
    _seed_wallet(db_session, agent_wallet, "500.00")
    service = WalletService(db_session)

    top_up = service.top_up_by_agent_cash(
        agent.id,
        customer_phone_number=customer.phone_number,
        amount=Decimal("150.00"),
        idempotency_key="agent-key",
        actor_id=agent.id,
        actor_role="agent",
    )
    (entry,) = _entries(db_session, "WALLET_TOP_UP_AGENT")
    assert entry.actor_id == agent.id
    assert entry.actor_role == "agent"
    assert entry.details["agent_id"] == str(agent.id)
    assert entry.details["customer_id"] == str(customer.id)
    assert entry.object_id == str(top_up.id)
