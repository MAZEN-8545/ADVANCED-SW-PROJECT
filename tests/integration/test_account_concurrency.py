"""PostgreSQL row-lock checks for account state transitions (US-02, US-26).

SQLite cannot verify SELECT ... FOR UPDATE behavior, so these tests run only
against an explicitly configured disposable PostgreSQL test database.
"""

import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app.accounts_wallet.errors import (
    AccountAlreadyBlockedError,
    AccountNotBlockedError,
    PhoneAlreadyRegisteredError,
)
from app.accounts_wallet.models import (
    Account,
    AccountStatus,
    FundsHold,
    LedgerEntry,
    VerificationLevel,
    Wallet,
    WalletTopUp,
)
from app.accounts_wallet.service import (
    block_account,
    register_agent,
    register_customer,
    request_verification_upgrade,
    unblock_account,
)
from app.shared.audit import AuditEntry
from app.shared.db import Base


@pytest.fixture
def account_postgres_env():
    database_url = os.getenv("PAYLINK_TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set PAYLINK_TEST_DATABASE_URL to run account PostgreSQL tests")

    schema = f"account_test_{uuid4().hex}"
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
        yield sessions
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


def _seed_customer(
    sessions,
    *,
    phone: str,
    verification_level: VerificationLevel | None = None,
):
    with sessions.begin() as session:
        customer, _wallet = register_customer(
            session,
            phone_number=phone,
            display_name="Concurrency Customer",
            password="CorrectHorse1!",
        )
        if verification_level is not None:
            customer.verification_level = verification_level
        customer_id = customer.id
    return customer_id


def _entries(session, action: str, account_id) -> list[AuditEntry]:
    return list(
        session.scalars(
            select(AuditEntry)
            .where(
                AuditEntry.action == action,
                AuditEntry.object_id == str(account_id),
            )
            .order_by(AuditEntry.id)
        )
    )


def test_concurrent_blocks_serialize_with_one_winner_and_exact_audit_count(
    account_postgres_env,
):
    sessions = account_postgres_env
    account_id = _seed_customer(sessions, phone="01000000801")
    staff_id = uuid4()
    barrier = Barrier(2)

    def attempt(reason: str) -> str:
        try:
            with sessions.begin() as session:
                barrier.wait(timeout=10)
                block_account(
                    session,
                    account_id,
                    reason=reason,
                    actor_id=staff_id,
                    actor_role="support",
                )
            return "blocked"
        except AccountAlreadyBlockedError:
            return "already-blocked"

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(attempt, ["first block", "second block"]))

    assert sorted(results) == ["already-blocked", "blocked"]
    with sessions() as session:
        account = session.get(Account, account_id)
        assert account is not None
        assert account.status is AccountStatus.BLOCKED
        assert account.block_reason in {"first block", "second block"}
        assert account.blocked_until is None
        entries = _entries(session, "ACCOUNT_BLOCKED", account_id)
        assert len(entries) == 1
        assert entries[0].reason == account.block_reason
        assert entries[0].actor_id == staff_id
        assert entries[0].actor_role == "support"


def test_concurrent_unblocks_serialize_with_one_winner_and_exact_audit_count(
    account_postgres_env,
):
    sessions = account_postgres_env
    account_id = _seed_customer(sessions, phone="01000000802")
    with sessions.begin() as session:
        block_account(
            session,
            account_id,
            reason="initial block",
            actor_id=uuid4(),
            actor_role="support",
        )
    staff_id = uuid4()
    barrier = Barrier(2)

    def attempt(_: int) -> str:
        try:
            with sessions.begin() as session:
                barrier.wait(timeout=10)
                unblock_account(
                    session,
                    account_id,
                    actor_id=staff_id,
                    actor_role="support",
                )
            return "unblocked"
        except AccountNotBlockedError:
            return "not-blocked"

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(attempt, range(2)))

    assert sorted(results) == ["not-blocked", "unblocked"]
    with sessions() as session:
        account = session.get(Account, account_id)
        assert account is not None
        assert account.status is AccountStatus.ACTIVE
        assert account.block_reason is None
        assert account.blocked_until is None
        assert len(_entries(session, "ACCOUNT_BLOCKED", account_id)) == 1
        unblocked = _entries(session, "ACCOUNT_UNBLOCKED", account_id)
        assert len(unblocked) == 1
        assert unblocked[0].actor_id == staff_id
        assert unblocked[0].actor_role == "support"
        assert unblocked[0].details == {"previous_reason": "initial block"}


def test_concurrent_block_and_unblock_serialize_with_exact_audit_count(
    account_postgres_env,
):
    sessions = account_postgres_env
    account_id = _seed_customer(sessions, phone="01000000803")
    staff_id = uuid4()
    barrier = Barrier(2)

    def block_attempt() -> str:
        with sessions.begin() as session:
            barrier.wait(timeout=10)
            block_account(
                session,
                account_id,
                reason="concurrent block",
                actor_id=staff_id,
                actor_role="support",
            )
        return "blocked"

    def unblock_attempt() -> str:
        try:
            with sessions.begin() as session:
                barrier.wait(timeout=10)
                unblock_account(
                    session,
                    account_id,
                    actor_id=staff_id,
                    actor_role="support",
                )
            return "unblocked"
        except AccountNotBlockedError:
            return "not-blocked"

    with ThreadPoolExecutor(max_workers=2) as executor:
        block_future = executor.submit(block_attempt)
        unblock_future = executor.submit(unblock_attempt)
        block_result = block_future.result()
        unblock_result = unblock_future.result()

    assert block_result == "blocked"
    assert unblock_result in {"unblocked", "not-blocked"}
    with sessions() as session:
        account = session.get(Account, account_id)
        assert account is not None
        assert len(_entries(session, "ACCOUNT_BLOCKED", account_id)) == 1
        if unblock_result == "unblocked":
            assert account.status is AccountStatus.ACTIVE
            assert account.block_reason is None
            assert account.blocked_until is None
            assert len(_entries(session, "ACCOUNT_UNBLOCKED", account_id)) == 1
        else:
            assert account.status is AccountStatus.BLOCKED
            assert account.block_reason == "concurrent block"
            assert account.blocked_until is None
            assert _entries(session, "ACCOUNT_UNBLOCKED", account_id) == []


def test_concurrent_verification_upgrades_write_exactly_one_audit(
    account_postgres_env,
):
    sessions = account_postgres_env
    customer_id = _seed_customer(
        sessions,
        phone="01000000804",
        verification_level=VerificationLevel.BASIC,
    )
    barrier = Barrier(2)

    def attempt(_: int) -> str:
        with sessions.begin() as session:
            barrier.wait(timeout=10)
            result = request_verification_upgrade(
                session,
                customer_id,
                simulated_outcome="approved",
                actor_id=customer_id,
                actor_role="customer",
            )
        return result.outcome

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(attempt, range(2)))

    assert results == ["approved", "approved"]
    with sessions() as session:
        account = session.get(Account, customer_id)
        assert account is not None
        assert account.verification_level is VerificationLevel.VERIFIED
        entries = _entries(session, "ACCOUNT_VERIFICATION_UPGRADED", customer_id)
        assert len(entries) == 1
        assert entries[0].actor_id == customer_id
        assert entries[0].actor_role == "customer"


def test_concurrent_duplicate_customer_registration_keeps_loser_session_usable(
    account_postgres_env,
):
    sessions = account_postgres_env
    phone = "01000000805"
    loser_flush_started = Event()

    def before_flush(session, _flush_context, _instances):
        if session.info.get("race_loser"):
            loser_flush_started.set()

    event.listen(Session, "before_flush", before_flush)
    try:
        with sessions() as winner:
            register_customer(
                winner,
                phone_number=phone,
                display_name="Winner",
                password="CorrectHorse1!",
            )

            def loser_attempt():
                with sessions() as loser:
                    loser.info["race_loser"] = True
                    try:
                        register_customer(
                            loser,
                            phone_number=phone,
                            display_name="Loser",
                            password="CorrectHorse1!",
                        )
                    except PhoneAlreadyRegisteredError:
                        phone_count = loser.scalar(
                            select(func.count())
                            .select_from(Account)
                            .where(Account.phone_number == phone)
                        )
                        replacement, _wallet = register_customer(
                            loser,
                            phone_number="01000000806",
                            display_name="Replacement",
                            password="CorrectHorse1!",
                        )
                        loser.commit()
                        return ("duplicate-recovered", phone_count, replacement.phone_number)
                    loser.commit()
                    return ("unexpected-success", None, None)

            with ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(loser_attempt)
                assert loser_flush_started.wait(timeout=10)
                winner.commit()
                outcome = future.result(timeout=10)
    finally:
        event.remove(Session, "before_flush", before_flush)

    assert outcome == ("duplicate-recovered", 1, "01000000806")
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(Account)) == 2
        assert session.scalar(select(func.count()).select_from(Wallet)) == 2
        entries = session.scalars(
            select(AuditEntry)
            .where(AuditEntry.action == "ACCOUNT_REGISTERED")
            .order_by(AuditEntry.id)
        ).all()
        assert len(entries) == 2


def _agent_kwargs(phone_number: str, terminal_code: str) -> dict[str, str]:
    return {
        "phone_number": phone_number,
        "password": "CorrectHorse1!",
        "display_name": "Concurrency Agent",
        "terminal_code": terminal_code,
        "shop_name": "Concurrency Shop",
        "shop_address": "1 Test Street",
    }


def test_concurrent_duplicate_agent_registration_keeps_loser_session_usable(
    account_postgres_env,
):
    sessions = account_postgres_env
    phone = "01100000801"
    loser_flush_started = Event()

    def before_flush(session, _flush_context, _instances):
        if session.info.get("race_loser"):
            loser_flush_started.set()

    event.listen(Session, "before_flush", before_flush)
    try:
        with sessions() as winner:
            register_agent(winner, **_agent_kwargs(phone, "AG-RACE-W"))

            def loser_attempt():
                with sessions() as loser:
                    loser.info["race_loser"] = True
                    try:
                        register_agent(loser, **_agent_kwargs(phone, "AG-RACE-L"))
                    except PhoneAlreadyRegisteredError:
                        replacement, _wallet = register_agent(
                            loser,
                            **_agent_kwargs("01100000802", "AG-RACE-L"),
                        )
                        loser.commit()
                        return "duplicate-recovered", replacement.terminal_code
                    loser.commit()
                    return "unexpected-success", None

            with ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(loser_attempt)
                assert loser_flush_started.wait(timeout=10)
                winner.commit()
                outcome = future.result(timeout=10)
    finally:
        event.remove(Session, "before_flush", before_flush)

    assert outcome == ("duplicate-recovered", "AG-RACE-L")
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(Account)) == 2
        assert session.scalar(select(func.count()).select_from(Wallet)) == 2
        entries = session.scalars(
            select(AuditEntry).where(AuditEntry.action == "AGENT_CREATED").order_by(AuditEntry.id)
        ).all()
        assert len(entries) == 2
