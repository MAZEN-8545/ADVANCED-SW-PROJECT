from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app.accounts_wallet.errors import (
    HoldStateError,
    IdempotencyConflictError,
    InsufficientFundsError,
)
from app.accounts_wallet.models import (
    Account,
    FundsHold,
    HoldStatus,
    LedgerEntry,
    LedgerEntryType,
    Wallet,
    WalletTopUp,
)
from app.accounts_wallet.service import (
    WalletService,
    register_agent,
    register_customer,
)
from app.shared.audit import AuditEntry
from app.shared.db import Base


@pytest.fixture
def wallet_postgres_env():
    import os

    database_url = os.getenv("PAYLINK_TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set PAYLINK_TEST_DATABASE_URL to run wallet PostgreSQL tests")

    schema = f"wallet_test_{uuid4().hex}"

    admin = create_engine(database_url)
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))

    engine = create_engine(
        database_url,
        connect_args={"options": f"-csearch_path={schema}"},
    )

    tables = [
        Account.__table__,
        Wallet.__table__,
        LedgerEntry.__table__,
        FundsHold.__table__,
        WalletTopUp.__table__,
        AuditEntry.__table__,
    ]

    sessions = sessionmaker(
        bind=engine,
        autoflush=False,
        expire_on_commit=False,
    )

    try:
        Base.metadata.create_all(engine, tables=tables)

        with sessions.begin() as session:
            _, wallet = register_customer(
                session,
                phone_number="01000000999",
                display_name="HC4 Test Customer",
                password="CorrectHorse1!",
            )

            wallet_id = wallet.id

            session.add(
                LedgerEntry(
                    wallet_id=wallet_id,
                    type=LedgerEntryType.TOP_UP,
                    available_delta=Decimal("500.00"),
                    held_delta=Decimal("0.00"),
                    reference="hc4-seed",
                    description="HC4 initial balance",
                )
            )

        yield sessions, wallet_id

    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


def test_concurrent_holds_cannot_overspend(wallet_postgres_env):
    sessions, wallet_id = wallet_postgres_env

    barrier = Barrier(2)

    def attempt_hold(reference):
        try:
            with sessions.begin() as session:
                barrier.wait(timeout=10)

                WalletService(session).hold(
                    wallet_id,
                    Decimal("350.00"),
                    reference,
                )

            return "held"

        except InsufficientFundsError:
            return "insufficient"

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(
            executor.map(
                attempt_hold,
                ["hc4-payment-A", "hc4-payment-B"],
            )
        )

    assert results.count("held") == 1
    assert results.count("insufficient") == 1

    with sessions() as session:
        balances = WalletService(session).balances(wallet_id)

        hold_count = session.scalar(
            select(func.count()).select_from(FundsHold).where(FundsHold.wallet_id == wallet_id)
        )

        ledger_count = session.scalar(
            select(func.count())
            .select_from(LedgerEntry)
            .where(
                LedgerEntry.wallet_id == wallet_id,
                LedgerEntry.type == LedgerEntryType.PAYMENT_HOLD,
            )
        )

    assert balances.available == Decimal("150.00")
    assert balances.held == Decimal("350.00")
    assert hold_count == 1
    assert ledger_count == 1


def test_concurrent_duplicate_capture_writes_one_capture(wallet_postgres_env):
    sessions, wallet_id = wallet_postgres_env
    reference = "hc-capture-duplicate"
    with sessions.begin() as session:
        WalletService(session).hold(wallet_id, Decimal("350.00"), reference)

    barrier = Barrier(2)

    def attempt_capture(_):
        with sessions.begin() as session:
            barrier.wait(timeout=10)
            WalletService(session).capture(wallet_id, Decimal("350.00"), reference)
        return "captured"

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(attempt_capture, range(2)))

    assert results == ["captured", "captured"]

    with sessions() as session:
        balances = WalletService(session).balances(wallet_id)
        capture_count = session.scalar(
            select(func.count())
            .select_from(LedgerEntry)
            .where(
                LedgerEntry.wallet_id == wallet_id,
                LedgerEntry.reference == reference,
                LedgerEntry.type == LedgerEntryType.PAYMENT_CAPTURE,
            )
        )

    assert balances.available == Decimal("150.00")
    assert balances.held == Decimal("0.00")
    assert capture_count == 1


def test_concurrent_duplicate_refund_credits_once(wallet_postgres_env):
    sessions, wallet_id = wallet_postgres_env
    reference = "hc-refund-duplicate"
    approved_by = uuid4()
    with sessions.begin() as session:
        service = WalletService(session)
        service.hold(wallet_id, Decimal("350.00"), reference)
        service.capture(wallet_id, Decimal("350.00"), reference)

    barrier = Barrier(2)

    def attempt_refund(_):
        with sessions.begin() as session:
            barrier.wait(timeout=10)
            WalletService(session).credit_refund(
                wallet_id,
                Decimal("350.00"),
                reference,
                approved_by,
            )
        return "refunded"

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(attempt_refund, range(2)))

    assert results == ["refunded", "refunded"]

    with sessions() as session:
        balances = WalletService(session).balances(wallet_id)
        refund_count = session.scalar(
            select(func.count())
            .select_from(LedgerEntry)
            .where(
                LedgerEntry.wallet_id == wallet_id,
                LedgerEntry.reference == reference,
                LedgerEntry.type == LedgerEntryType.REFUND,
            )
        )

    assert balances.available == Decimal("500.00")
    assert balances.held == Decimal("0.00")
    assert refund_count == 1


def test_concurrent_capture_and_release_have_one_winner(wallet_postgres_env):
    sessions, wallet_id = wallet_postgres_env
    reference = "hc-capture-release-conflict"
    with sessions.begin() as session:
        WalletService(session).hold(wallet_id, Decimal("350.00"), reference)

    barrier = Barrier(2)

    def attempt(operation):
        try:
            with sessions.begin() as session:
                barrier.wait(timeout=10)
                getattr(WalletService(session), operation)(
                    wallet_id,
                    Decimal("350.00"),
                    reference,
                )
            return operation
        except HoldStateError:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(attempt, ["capture", "release"]))

    assert results.count("conflict") == 1

    with sessions() as session:
        hold = session.scalar(
            select(FundsHold).where(
                FundsHold.wallet_id == wallet_id,
                FundsHold.payment_reference == reference,
            )
        )
        terminal_count = session.scalar(
            select(func.count())
            .select_from(LedgerEntry)
            .where(
                LedgerEntry.wallet_id == wallet_id,
                LedgerEntry.reference == reference,
                LedgerEntry.type.in_(
                    (LedgerEntryType.PAYMENT_CAPTURE, LedgerEntryType.HOLD_RELEASE)
                ),
            )
        )
        balances = WalletService(session).balances(wallet_id)

    assert hold.status in {HoldStatus.CAPTURED, HoldStatus.RELEASED}
    assert terminal_count == 1
    if hold.status is HoldStatus.CAPTURED:
        assert balances.available == Decimal("150.00")
    else:
        assert balances.available == Decimal("500.00")
    assert balances.held == Decimal("0.00")


def test_concurrent_same_idempotency_key_credits_one_card_top_up(wallet_postgres_env):
    sessions, wallet_id = wallet_postgres_env
    with sessions() as session:
        account_id = session.scalar(select(Wallet.account_id).where(Wallet.id == wallet_id))

    barrier = Barrier(2)

    def attempt(_):
        with sessions.begin() as session:
            barrier.wait(timeout=10)
            top_up = WalletService(session).top_up_by_card(
                account_id,
                amount=Decimal("100.00"),
                card_token="ok-pg-card",
                idempotency_key="pg-card-key",
            )
        return str(top_up.id)

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(attempt, range(2)))

    assert len(set(results)) == 1
    with sessions() as session:
        top_up_count = session.scalar(select(func.count()).select_from(WalletTopUp))
        balance = WalletService(session).balances(wallet_id)

    assert top_up_count == 1
    assert balance.available == Decimal("600.00")


def test_concurrent_agent_top_ups_cannot_overdraw_the_agent(wallet_postgres_env):
    sessions, _ = wallet_postgres_env
    with sessions.begin() as session:
        agent, agent_wallet = register_agent(
            session,
            phone_number="01000000998",
            display_name="PG Agent",
            terminal_code="PG-AGENT",
            shop_name="PG Shop",
            shop_address="PG Address",
            password="CorrectHorse1!",
        )
        customer, _ = register_customer(
            session,
            phone_number="01000000997",
            display_name="PG Customer",
            password="CorrectHorse1!",
        )
        session.add(
            LedgerEntry(
                wallet_id=agent_wallet.id,
                type=LedgerEntryType.TOP_UP,
                available_delta=Decimal("500.00"),
                held_delta=Decimal("0.00"),
                reference="pg-agent-seed",
                description="PG agent initial balance",
            )
        )
        agent_id = agent.id
        agent_wallet_id = agent_wallet.id

    barrier = Barrier(2)

    def attempt(key):
        try:
            with sessions.begin() as session:
                barrier.wait(timeout=10)
                WalletService(session).top_up_by_agent_cash(
                    agent_id,
                    customer_phone_number="01000000997",
                    amount=Decimal("350.00"),
                    idempotency_key=key,
                )
            return "topped-up"
        except InsufficientFundsError:
            return "insufficient"

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(attempt, ["pg-agent-a", "pg-agent-b"]))

    assert sorted(results) == ["insufficient", "topped-up"]
    with sessions() as session:
        top_up_count = session.scalar(select(func.count()).select_from(WalletTopUp))
        agent_balance = WalletService(session).balances(agent_wallet_id)
        customer_account_id = session.scalar(
            select(Account.id).where(Account.phone_number == "01000000997")
        )
        customer_wallet_id = session.scalar(
            select(Wallet.id).where(Wallet.account_id == customer_account_id)
        )
        customer_balance = WalletService(session).balances(customer_wallet_id)

    assert top_up_count == 1
    assert agent_balance.available == Decimal("150.00")
    assert customer_balance.available == Decimal("350.00")


def test_concurrent_same_idempotency_key_with_different_payload_conflicts(
    wallet_postgres_env,
):
    sessions, wallet_id = wallet_postgres_env
    with sessions() as session:
        account_id = session.scalar(select(Wallet.account_id).where(Wallet.id == wallet_id))

    barrier = Barrier(2)

    def attempt(amount: str) -> tuple[str, str | None]:
        try:
            with sessions.begin() as session:
                barrier.wait(timeout=10)
                top_up = WalletService(session).top_up_by_card(
                    account_id,
                    amount=Decimal(amount),
                    card_token="ok-pg-card",
                    idempotency_key="pg-conflict-key",
                )
            return "created", str(top_up.id)
        except IdempotencyConflictError:
            return "conflict", None

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(attempt, ["100.00", "250.00"]))

    assert sorted(kind for kind, _value in results) == ["conflict", "created"]
    created_id = next(value for kind, value in results if kind == "created")
    with sessions() as session:
        top_ups = list(session.scalars(select(WalletTopUp)))
        assert len(top_ups) == 1
        assert str(top_ups[0].id) == created_id
        assert top_ups[0].amount in {Decimal("100.00"), Decimal("250.00")}
        balance = WalletService(session).balances(wallet_id)
        assert balance.available == Decimal("500.00") + top_ups[0].amount
        audit_count = session.scalar(
            select(func.count())
            .select_from(AuditEntry)
            .where(AuditEntry.action == "WALLET_TOP_UP_CARD")
        )
        assert audit_count == 1
