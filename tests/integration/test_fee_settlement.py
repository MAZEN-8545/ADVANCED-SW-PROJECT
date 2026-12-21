"""PostgreSQL checks for fee settlement and reversal (Slice G).

SQLite unit tests prove the ledger arithmetic. These tests prove the real
row-locking path: concurrent duplicate postings must produce one entry, and a
settlement followed by a refund must conserve money.
"""

import os
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app.accounts_wallet import models as wallet_models  # noqa: F401
from app.accounts_wallet.fee_ledger import FeeLedgerAdapter
from app.accounts_wallet.models import (
    PLATFORM_ACCOUNT_ID,
    LedgerEntry,
    LedgerEntryType,
    Platform,
    Wallet,
)
from app.accounts_wallet.service import WalletService, register_agent
from app.fees_commissions import models as fee_models  # noqa: F401
from app.fees_commissions.cache import FeeConfigCache
from app.fees_commissions.config import CommissionRule, FeesRules
from app.fees_commissions.repository import FeeConfigRepository
from app.fees_commissions.service import ConfiguredFeeService
from app.payment_processing.contracts import PaymentFee
from app.shared.db import Base

REFERENCE = uuid4()
APPROVER = uuid4()


def _rules() -> FeesRules:
    return FeesRules(
        fees={},
        commission=CommissionRule(agent_share_of_fee=Decimal("0.40")),
    )


def _service() -> ConfiguredFeeService:
    repository = FeeConfigRepository(defaults=_rules())
    return ConfiguredFeeService(
        repository,
        FeeConfigCache(repository),
        ledger=FeeLedgerAdapter(),
    )


def _balance(session, account_id) -> Decimal:
    wallet = WalletService(session).wallet_for_account(account_id)
    return WalletService(session).balances(wallet.id).available


@pytest.fixture
def settlement_env():
    database_url = os.getenv("PAYLINK_TEST_DATABASE_URL") or os.getenv("DATABASE_URL")
    if not database_url:
        pytest.skip("Set PAYLINK_TEST_DATABASE_URL to run fee settlement PostgreSQL tests")

    schema = f"fee_settlement_test_{uuid4().hex}"
    admin = create_engine(database_url)
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))

    engine = create_engine(database_url, connect_args={"options": f"-csearch_path={schema}"})
    sessions = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    try:
        Base.metadata.create_all(engine)
        with sessions.begin() as session:
            platform = Platform(id=PLATFORM_ACCOUNT_ID, display_name="PayLink Platform")
            session.add(platform)
            session.flush()
            session.add(Wallet(account_id=platform.id, currency="EGP"))
            agent, _ = register_agent(
                session,
                phone_number="01000000001",
                display_name="Shop Agent",
                terminal_code="T-001",
                shop_name="Shop",
                shop_address="Street",
                password="CorrectHorse1!",
            )
            platform_id = platform.id
            agent_id = agent.id
        yield SimpleNamespace(sessions=sessions, platform_id=platform_id, agent_id=agent_id)
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


def test_settlement_then_reversal_conserves_money(settlement_env):
    env = settlement_env
    service = _service()
    fee = PaymentFee(Decimal("2.50"), Decimal("1.00"))

    with env.sessions.begin() as session:
        service.settle(session, env.agent_id, REFERENCE, fee)

    with env.sessions() as session:
        assert _balance(session, env.platform_id) == Decimal("1.50")
        assert _balance(session, env.agent_id) == Decimal("1.00")

    with env.sessions.begin() as session:
        service.reverse(session, env.agent_id, REFERENCE, fee, APPROVER)

    with env.sessions() as session:
        assert _balance(session, env.platform_id) == Decimal("0.00")
        assert _balance(session, env.agent_id) == Decimal("0.00")
        entries = session.scalars(
            select(LedgerEntry).where(LedgerEntry.reference == str(REFERENCE))
        ).all()
        # FEE_INCOME + COMMISSION_DEBIT + COMMISSION_CREDIT, then the two mirrored
        # reversal rows and the negative FEE_INCOME row.
        assert len(entries) == 6


def test_concurrent_duplicate_fee_income_posts_once(settlement_env):
    env = settlement_env
    barrier = Barrier(2)

    def post() -> None:
        with env.sessions.begin() as session:
            barrier.wait(timeout=10)
            WalletService(session).post_fee_income(str(REFERENCE), Decimal("2.50"))

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(post), executor.submit(post)]
        for future in futures:
            future.result()

    with env.sessions() as session:
        assert _balance(session, env.platform_id) == Decimal("2.50")
        count = session.scalar(
            select(func.count())
            .select_from(LedgerEntry)
            .where(
                LedgerEntry.reference == str(REFERENCE),
                LedgerEntry.type == LedgerEntryType.FEE_INCOME,
            )
        )
        assert count == 1


def test_concurrent_duplicate_commission_pays_once(settlement_env):
    env = settlement_env
    fee = PaymentFee(Decimal("2.50"), Decimal("1.00"))
    with env.sessions.begin() as session:
        _service().settle(session, env.agent_id, REFERENCE, fee)

    barrier = Barrier(2)

    def pay() -> None:
        with env.sessions.begin() as session:
            barrier.wait(timeout=10)
            WalletService(session).pay_commission(env.agent_id, str(REFERENCE), Decimal("1.00"))

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(pay), executor.submit(pay)]
        for future in futures:
            future.result()

    with env.sessions() as session:
        assert _balance(session, env.platform_id) == Decimal("1.50")
        assert _balance(session, env.agent_id) == Decimal("1.00")
        commission_credits = session.scalar(
            select(func.count())
            .select_from(LedgerEntry)
            .where(
                LedgerEntry.reference == str(REFERENCE),
                LedgerEntry.type == LedgerEntryType.COMMISSION_CREDIT,
            )
        )
        commission_debits = session.scalar(
            select(func.count())
            .select_from(LedgerEntry)
            .where(
                LedgerEntry.reference == str(REFERENCE),
                LedgerEntry.type == LedgerEntryType.COMMISSION_DEBIT,
            )
        )
        assert commission_credits == 1
        assert commission_debits == 1
