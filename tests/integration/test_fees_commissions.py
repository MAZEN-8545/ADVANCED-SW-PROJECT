"""PostgreSQL concurrency checks for fee-configuration updates (Fix 2).

These tests are skipped unless a PostgreSQL URL is available. SQLite tests cannot
prove row locking or the empty-table bootstrap race, so none of these assertions
are approximated with SQLite.
"""

import os
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app.fees_commissions import models  # noqa: F401
from app.fees_commissions.cache import FeeConfigCache
from app.fees_commissions.config import CommissionRule, FeesRules, FixedRule
from app.fees_commissions.models import FeeConfig, FeeConfigAudit
from app.fees_commissions.repository import FeeConfigRepository
from app.fees_commissions.service import ConfiguredFeeService
from app.payment_processing.contracts import PayableService, Principal
from app.shared.audit import AuditEntry
from app.shared.db import Base

ADMIN = uuid4()


def _rules(*, electricity: str = "2.50", water: str = "2.50") -> FeesRules:
    return FeesRules(
        fees={
            "electricity": FixedRule(type="fixed", amount=Decimal(electricity)),
            "water": FixedRule(type="fixed", amount=Decimal(water)),
        },
        commission=CommissionRule(agent_share_of_fee=Decimal("0.40")),
    )


def _service() -> ConfiguredFeeService:
    repository = FeeConfigRepository(defaults=_rules())
    return ConfiguredFeeService(repository, FeeConfigCache(repository))


def _quote(service: ConfiguredFeeService, session) -> Decimal:
    return service.quote(
        session,
        PayableService(
            service_id="electricity",
            biller_code="ELECTROCO",
            customer_identifier="meter-123",
        ),
        Decimal("100.00"),
        Principal(account_id=uuid4(), role="customer"),
    ).fee


@pytest.fixture
def fees_postgres_sessions():
    database_url = os.getenv("PAYLINK_TEST_DATABASE_URL") or os.getenv("DATABASE_URL")
    if not database_url:
        pytest.skip("Set PAYLINK_TEST_DATABASE_URL to run fee PostgreSQL tests")

    schema = f"fees_test_{uuid4().hex}"
    admin = create_engine(database_url)
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))

    engine = create_engine(database_url, connect_args={"options": f"-csearch_path={schema}"})
    sessions = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    try:
        Base.metadata.create_all(
            engine,
            tables=[FeeConfig.__table__, FeeConfigAudit.__table__, AuditEntry.__table__],
        )
        yield sessions
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


def test_concurrent_updates_to_existing_config_preserve_both_fields(fees_postgres_sessions):
    sessions = fees_postgres_sessions
    with sessions.begin() as session:
        FeeConfigRepository(defaults=_rules()).save(
            session,
            _rules(),
            actor=ADMIN,
            reason="seed",
            action="CONFIG_REPLACED",
        )

    barrier = Barrier(2)

    def update(key: str, amount: str) -> str:
        service = _service()
        with sessions.begin() as session:
            barrier.wait(timeout=10)
            service.update_fee_rule(
                session,
                key,
                FixedRule(type="fixed", amount=Decimal(amount)),
                actor=ADMIN,
                reason=f"update {key}",
            )
        return key

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(update, "electricity", "3.00"),
            executor.submit(update, "water", "4.00"),
        ]
        for future in futures:
            future.result()

    with sessions() as session:
        row = session.get(FeeConfig, 1)
        assert row is not None
        assert row.version == 3
        stored = FeesRules.model_validate(row.payload)
        assert stored.fees["electricity"].amount == Decimal("3.00")
        assert stored.fees["water"].amount == Decimal("4.00")

        audits = session.scalars(select(FeeConfigAudit).order_by(FeeConfigAudit.version)).all()

    assert [audit.version for audit in audits] == [1, 2, 3]
    assert audits[0].previous_payload is None
    assert audits[1].previous_payload == audits[0].payload
    assert audits[2].previous_payload == audits[1].payload


def test_concurrent_first_updates_have_one_version_1_and_keep_both_fields(
    fees_postgres_sessions,
):
    sessions = fees_postgres_sessions
    barrier = Barrier(2)

    def update(key: str, amount: str) -> str:
        service = _service()
        with sessions.begin() as session:
            barrier.wait(timeout=10)
            service.update_fee_rule(
                session,
                key,
                FixedRule(type="fixed", amount=Decimal(amount)),
                actor=ADMIN,
                reason=f"first update {key}",
            )
        return key

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(update, "electricity", "3.00"),
            executor.submit(update, "water", "4.00"),
        ]
        for future in futures:
            future.result()

    with sessions() as session:
        row = session.get(FeeConfig, 1)
        assert row is not None
        assert row.version == 2
        stored = FeesRules.model_validate(row.payload)
        assert stored.fees["electricity"].amount == Decimal("3.00")
        assert stored.fees["water"].amount == Decimal("4.00")

        audits = session.scalars(select(FeeConfigAudit).order_by(FeeConfigAudit.version)).all()

    assert [audit.version for audit in audits] == [1, 2]
    assert [audit.previous_payload is None for audit in audits] == [True, False]
    assert audits[1].previous_payload == audits[0].payload
    assert {audit.reason for audit in audits} == {
        "first update electricity",
        "first update water",
    }


def test_uncommitted_update_is_not_visible_to_another_session(fees_postgres_sessions):
    sessions = fees_postgres_sessions
    with sessions.begin() as session:
        FeeConfigRepository(defaults=_rules()).save(
            session,
            _rules(),
            actor=ADMIN,
            reason="seed",
            action="CONFIG_REPLACED",
        )

    service = _service()
    with sessions() as reader:
        assert _quote(service, reader) == Decimal("2.50")

        with sessions() as writer:
            service.update_fee_rule(
                writer,
                "electricity",
                FixedRule(type="fixed", amount=Decimal("3.00")),
                actor=ADMIN,
                reason="pending update",
            )

            assert _quote(service, reader) == Decimal("2.50")
            writer.rollback()

        assert _quote(service, reader) == Decimal("2.50")
