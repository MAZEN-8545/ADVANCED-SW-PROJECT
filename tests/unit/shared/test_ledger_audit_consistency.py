"""NFR-5 / FR-25: every ledger money movement has a traceable audit record.

This exercises the real wallet ledger, fee ledger adapter, fee service and
payment lifecycle on one database, covering card and agent-cash top-ups plus
completed, refunded and failed payments. Every ledger entry must resolve to an
audit row with actor role, timestamp, action and reason; the number of
unmatched ledger entries is zero.
"""

from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.accounts_wallet.adapter import WalletAdapter
from app.accounts_wallet.fee_ledger import FeeLedgerAdapter
from app.accounts_wallet.models import (
    PLATFORM_ACCOUNT_ID,
    LedgerEntry,
    LedgerEntryType,
    Platform,
    Wallet,
)
from app.accounts_wallet.service import WalletService, register_agent, register_customer
from app.biller_integration.base import BillerResult, BillerStatus
from app.fees_commissions.config import FeesRules
from app.fees_commissions.service import FeeService
from app.payment_processing.config import PaymentRules
from app.payment_processing.contracts import (
    PayableService,
    PaymentPorts,
    Principal,
)
from app.payment_processing.records import approve_refund, request_refund
from app.payment_processing.service import PaymentService
from app.payment_processing.state import PaymentStatus
from app.shared.audit import AuditEntry
from app.shared.db import Base

NOW = datetime(2026, 12, 19, 12, 0)


class Clock:
    def __call__(self) -> datetime:
        return NOW


class Catalog:
    def payable(self, _session, service_id, fields):
        return PayableService(
            service_id=service_id,
            biller_code="ELECTROCO",
            customer_identifier=fields["number"],
        )


class Fraud:
    def rejection_reason(self, _session, _payer, _reference, _amount):
        return None


class Billers:
    def __init__(self, status=BillerStatus.SUCCESS):
        self.status = status
        self.reason = "biller response"

    async def inquire(self, _service):
        return Decimal("100.00")

    async def pay(self, _biller_code, request):
        return BillerResult(
            request.payment_ref,
            self.status,
            "biller-ref-1",
            reason=self.reason,
        )

    async def query_status(self, _biller_code, reference):
        return BillerResult(reference, BillerStatus.UNKNOWN)

    async def verify_callback(self, _biller_code, _headers, _body):
        return False


class Notifications:
    def enqueue(self, _session, _notice):
        return None

    def history(self, _session, _reference):
        return []


class StaticAuth:
    def authenticate(self, _token):
        return None


@pytest.fixture()
def flow_env():
    from app.notifications import models as notification_models  # noqa: F401
    from app.payment_processing import models as payment_models  # noqa: F401

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)

    with sessions.begin() as session:
        session.add(Platform(id=PLATFORM_ACCOUNT_ID, display_name="PayLink Platform"))
        session.flush()
        session.add(Wallet(account_id=PLATFORM_ACCOUNT_ID, currency="EGP"))
        session.flush()
        customer, _customer_wallet = register_customer(
            session,
            phone_number="01000000020",
            display_name="Audit Customer",
            password="CorrectHorse1!",
        )
        agent, _agent_wallet = register_agent(
            session,
            phone_number="01000000021",
            display_name="Audit Agent",
            password="CorrectHorse1!",
            terminal_code="AUDIT-1",
            shop_name="Audit Shop",
            shop_address="1 Audit Street",
            actor_id=uuid4(),
            actor_role="admin",
        )

    clock = Clock()
    billers = Billers()
    ports = PaymentPorts(
        auth=StaticAuth(),
        catalog=Catalog(),
        wallet=WalletAdapter(),
        fraud=Fraud(),
        fees=FeeService.from_rules(FeesRules.load(), clock=clock, ledger=FeeLedgerAdapter()),
        billers=billers,
        notifications=Notifications(),
    )
    service = PaymentService(sessions, ports, PaymentRules.load(), clock)

    yield SimpleNamespace(
        sessions=sessions,
        customer=customer,
        agent=agent,
        billers=billers,
        service=service,
    )
    Base.metadata.drop_all(engine)
    engine.dispose()


async def _complete_payment(service, payer, key):
    inquiry = await service.inquire(payer, "electricity", {"number": "12345678"}, None)
    payment = await service.confirm(payer, inquiry.reference, key)
    assert payment.status is PaymentStatus.COMPLETED
    return payment


@pytest.mark.asyncio
async def test_every_ledger_movement_maps_to_an_audit_record(flow_env):
    env = flow_env
    customer = env.customer
    agent = env.agent

    with env.sessions.begin() as session:
        wallet = WalletService(session)
        wallet.top_up_by_card(
            customer.id,
            amount=Decimal("500.00"),
            card_token="ok-card",
            idempotency_key="customer-card",
            actor_id=customer.id,
            actor_role="customer",
        )
        wallet.top_up_by_card(
            agent.id,
            amount=Decimal("500.00"),
            card_token="ok-card",
            idempotency_key="agent-card",
            actor_id=agent.id,
            actor_role="agent",
        )
        wallet.top_up_by_agent_cash(
            agent.id,
            customer_phone_number=customer.phone_number,
            amount=Decimal("100.00"),
            idempotency_key="agent-cash",
            actor_id=agent.id,
            actor_role="agent",
        )

    agent_principal = Principal(agent.id, "agent")
    customer_principal = Principal(customer.id, "customer")
    staff = Principal(uuid4(), "support")

    completed = await _complete_payment(env.service, agent_principal, "agent-pay")
    request_refund(env.service, agent_principal, completed.reference, "wrong meter")
    approve_refund(env.service, staff, completed.reference)

    env.billers.status = BillerStatus.FAILED
    env.billers.reason = "biller refused"
    failed_inquiry = await env.service.inquire(
        customer_principal, "electricity", {"number": "87654321"}, None
    )
    failed = await env.service.confirm(customer_principal, failed_inquiry.reference, "customer-pay")
    assert failed.status is PaymentStatus.REFUNDED

    with env.sessions() as session:
        ledger = list(session.scalars(select(LedgerEntry).order_by(LedgerEntry.id)))
        audits = list(session.scalars(select(AuditEntry).order_by(AuditEntry.id)))

    assert {entry.type for entry in ledger} == set(LedgerEntryType)
    assert len(ledger) == 15

    unmatched: list[tuple[str, str]] = []
    movement_counts: dict[str, int] = {}
    for entry in ledger:
        movement_counts[entry.reference] = movement_counts.get(entry.reference, 0) + 1
    for entry in ledger:
        if entry.type is LedgerEntryType.TOP_UP:
            matching = [
                audit
                for audit in audits
                if audit.object_type == "wallet_top_up"
                and audit.details.get("reference") == entry.reference
            ]
            # One agent-cash top-up writes a debit and a credit for one action.
            expected_action = (
                "WALLET_TOP_UP_AGENT"
                if movement_counts[entry.reference] == 2
                else "WALLET_TOP_UP_CARD"
            )
        else:
            matching = [
                audit
                for audit in audits
                if audit.object_type == "payment" and audit.object_id == entry.reference
            ]
            if entry.type is LedgerEntryType.PAYMENT_HOLD:
                expected_action = "PAYMENT_FUNDS_HELD"
            elif entry.type is LedgerEntryType.PAYMENT_CAPTURE:
                expected_action = "PAYMENT_COMPLETED"
            elif entry.type is LedgerEntryType.HOLD_RELEASE:
                expected_action = "PAYMENT_REFUNDED"
            elif entry.type is LedgerEntryType.REFUND:
                expected_action = "REFUND_APPROVED"
            elif entry.type is LedgerEntryType.FEE_INCOME:
                expected_action = (
                    "PAYMENT_COMPLETED" if entry.available_delta > 0 else "REFUND_APPROVED"
                )
                specific = (
                    "FEE_INCOME_RECORDED" if entry.available_delta > 0 else "FEE_INCOME_REVERSED"
                )
                assert any(audit.action == specific for audit in matching)
            elif entry.type is LedgerEntryType.COMMISSION_DEBIT:
                expected_action = (
                    "PAYMENT_COMPLETED" if entry.available_delta < 0 else "REFUND_APPROVED"
                )
            else:
                assert entry.type is LedgerEntryType.COMMISSION_CREDIT
                expected_action = (
                    "PAYMENT_COMPLETED" if entry.available_delta > 0 else "REFUND_APPROVED"
                )

        action_audits = [audit for audit in matching if audit.action == expected_action]
        if not action_audits:
            unmatched.append((entry.type.value, str(entry.reference)))
            continue
        for audit in action_audits:
            assert audit.actor_role in {
                "customer",
                "agent",
                "support",
                "admin",
                "system",
            }
            assert audit.occurred_at is not None
            assert audit.action
            assert audit.reason

        # The agent-cash top-up writes one debit and one credit ledger row for
        # one business action, so both rows resolve to the same audit record.
        if entry.type is LedgerEntryType.TOP_UP:
            assert len(matching) == 1

    assert unmatched == []
