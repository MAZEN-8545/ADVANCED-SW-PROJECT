from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app.accounts_wallet.errors import InsufficientFundsError
from app.accounts_wallet.models import (
    Account,
    FundsHold,
    LedgerEntry,
    LedgerEntryType,
    Wallet,
)
from app.accounts_wallet.service import WalletService, register_customer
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
            select(func.count())
            .select_from(FundsHold)
            .where(FundsHold.wallet_id == wallet_id)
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
