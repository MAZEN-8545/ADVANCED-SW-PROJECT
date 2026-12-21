"""Fraud Checks domain tests (US-23, US-24, US-26 payment path, FR-24)."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import select

from app.accounts_wallet.models import Account, AccountStatus, VerificationLevel
from app.accounts_wallet.service import block_account, register_agent, register_customer
from app.fraud_checks import (
    REASON_ACCOUNT_BLOCKED,
    REASON_DAILY_LIMIT,
    REASON_SINGLE_PAYMENT_LIMITS,
    REASON_VELOCITY_LIMIT,
    ConfiguredFraudService,
    FraudAttempt,
    FraudConfigCache,
    FraudConfigRepository,
    FraudRules,
    FraudService,
)
from app.payment_processing.contracts import Principal
from app.payment_processing.models import Payment
from app.payment_processing.state import PaymentStatus
from app.shared.audit import AuditEntry

NOW = datetime(2026, 12, 18, 10, 0, tzinfo=UTC)


class Clock:
    def __init__(self, now=NOW):
        self.now = now

    def __call__(self):
        return self.now


def _customer(session, *, verified=False, phone="01000000001"):
    account, _ = register_customer(
        session,
        phone_number=phone,
        display_name="Customer",
        password="CorrectHorse1!",
    )
    if verified:
        account.verification_level = VerificationLevel.VERIFIED
    session.flush()
    return account


def _payment(
    session,
    payer_id,
    *,
    amount="100.00",
    status=PaymentStatus.COMPLETED,
    created_at=NOW,
):
    reference = uuid4()
    session.add(
        Payment(
            reference=reference,
            payer_id=payer_id,
            inquiry_reference=uuid4(),
            idempotency_key=str(reference),
            biller_code="ELECTROCO",
            amount=Decimal(amount),
            fee=Decimal("2.50"),
            commission=Decimal("0.00"),
            status=status,
            created_at=created_at,
            updated_at=created_at,
        )
    )
    session.flush()
    return reference


def test_single_payment_limits_reject_below_and_above_but_accept_boundaries(db_session):
    account = _customer(db_session, verified=True)
    payer = Principal(account.id, "customer")
    service = FraudService(clock=Clock())

    assert (
        service.rejection_reason(db_session, payer, uuid4(), Decimal("4.99"))
        == REASON_SINGLE_PAYMENT_LIMITS
    )
    assert (
        service.rejection_reason(db_session, payer, uuid4(), Decimal("10000.01"))
        == REASON_SINGLE_PAYMENT_LIMITS
    )
    assert service.rejection_reason(db_session, payer, uuid4(), Decimal("5.00")) is None
    assert service.rejection_reason(db_session, payer, uuid4(), Decimal("10000.00")) is None


def test_daily_limit_counts_committed_bill_amounts_and_excludes_current_reference(db_session):
    account = _customer(db_session)
    payer = Principal(account.id, "customer")
    service = FraudService(clock=Clock())

    earlier = NOW - timedelta(minutes=10)
    _payment(db_session, account.id, amount="4800.00", created_at=earlier)
    # Non-committed states do not count.
    _payment(
        db_session, account.id, amount="1000.00", status=PaymentStatus.REJECTED, created_at=earlier
    )
    _payment(
        db_session, account.id, amount="1000.00", status=PaymentStatus.FAILED, created_at=earlier
    )
    # Yesterday's payment does not count.
    _payment(db_session, account.id, amount="1000.00", created_at=NOW - timedelta(days=1))

    # 4800 + 300 exceeds the 5000 basic limit.
    assert (
        service.rejection_reason(db_session, payer, uuid4(), Decimal("300.00"))
        == REASON_DAILY_LIMIT
    )
    # 4800 + 200 fits exactly at the limit.
    assert service.rejection_reason(db_session, payer, uuid4(), Decimal("200.00")) is None
    # The current payment reference is excluded from historical totals.
    current = _payment(db_session, account.id, amount="300.00", created_at=earlier)
    assert service.rejection_reason(db_session, payer, current, Decimal("200.00")) is None


def test_verified_and_agent_accounts_use_the_higher_limit(db_session):
    verified = _customer(db_session, verified=True, phone="01000000002")
    agent, _ = register_agent(
        db_session,
        phone_number="01000000003",
        display_name="Agent",
        terminal_code="T-1",
        shop_name="Shop",
        shop_address="Address",
        password="CorrectHorse1!",
    )
    service = FraudService(clock=Clock())
    _payment(db_session, verified.id, amount="29000.00")
    _payment(db_session, agent.id, amount="29000.00")

    assert (
        service.rejection_reason(
            db_session, Principal(verified.id, "customer"), uuid4(), Decimal("600.00")
        )
        is None
    )
    agent_principal = Principal(agent.id, "agent")
    assert service.rejection_reason(db_session, agent_principal, uuid4(), Decimal("600.00")) is None
    assert (
        service.rejection_reason(
            db_session, Principal(verified.id, "customer"), uuid4(), Decimal("500.00")
        )
        is None
    )


def test_cairo_day_boundary_uses_configured_timezone(db_session):
    account = _customer(db_session)
    # 2026-12-18 22:30 UTC = 2026-12-19 00:30 Cairo; payment belongs to the next day.
    local_midnight = datetime(2026, 12, 18, 22, 0, tzinfo=UTC)
    _payment(db_session, account.id, amount="100.00", created_at=local_midnight)
    service = FraudService(clock=Clock(datetime(2026, 12, 18, 21, 59, tzinfo=UTC)))

    assert (
        service.rejection_reason(
            db_session, Principal(account.id, "customer"), uuid4(), Decimal("100.00")
        )
        is None
    )


def test_blocked_accounts_are_rejected_and_expired_temporary_blocks_allow_payment(db_session):
    account = _customer(db_session)
    payer = Principal(account.id, "customer")
    block_account(
        db_session,
        account.id,
        reason="support block",
        blocked_until=NOW + timedelta(minutes=5),
        now=NOW,
    )
    service = FraudService(clock=Clock())

    assert service.rejection_reason(db_session, payer, uuid4(), Decimal("100.00")) == (
        REASON_ACCOUNT_BLOCKED
    )
    expired = FraudService(clock=Clock(NOW + timedelta(minutes=6)))
    assert expired.rejection_reason(db_session, payer, uuid4(), Decimal("100.00")) is None


def test_velocity_sixth_attempt_blocks_for_ten_minutes_and_records_attempts_once(db_session):
    account = _customer(db_session)
    payer = Principal(account.id, "customer")
    clock = Clock()
    service = FraudService(clock=clock)

    for _ in range(5):
        assert service.rejection_reason(db_session, payer, uuid4(), Decimal("100.00")) is None
    sixth = uuid4()
    assert service.rejection_reason(db_session, payer, sixth, Decimal("100.00")) == (
        REASON_VELOCITY_LIMIT
    )
    # Repeating the same reference records it once and excludes it from history.
    service.rejection_reason(db_session, payer, sixth, Decimal("100.00"))
    assert db_session.query(FraudAttempt).filter(FraudAttempt.reference == sixth).count() == 1

    reloaded = db_session.get(Account, account.id)
    assert reloaded.status is AccountStatus.BLOCKED
    assert reloaded.block_reason == REASON_VELOCITY_LIMIT
    assert reloaded.blocked_until.replace(tzinfo=UTC) == NOW + timedelta(minutes=10)
    audit = db_session.scalars(
        select(AuditEntry).where(AuditEntry.action == "ACCOUNT_BLOCKED")
    ).all()
    assert len(audit) == 1
    assert audit[0].reason == REASON_VELOCITY_LIMIT

    # Still blocked one minute later.
    clock.now = NOW + timedelta(minutes=1)
    assert service.rejection_reason(db_session, payer, uuid4(), Decimal("100.00")) == (
        REASON_ACCOUNT_BLOCKED
    )
    # After the 10-minute block and 60-second sliding window expire, payment works again.
    clock.now = NOW + timedelta(minutes=11)
    assert service.rejection_reason(db_session, payer, uuid4(), Decimal("100.00")) is None


def test_velocity_counts_payment_attempt_rows_even_without_fraud_attempts(db_session):
    account = _customer(db_session)
    payer = Principal(account.id, "customer")
    for _ in range(5):
        _payment(db_session, account.id, amount="100.00")
    service = FraudService(clock=Clock())

    assert service.rejection_reason(db_session, payer, uuid4(), Decimal("100.00")) == (
        REASON_VELOCITY_LIMIT
    )
    assert db_session.get(Account, account.id).status is AccountStatus.BLOCKED


def test_configured_service_updates_daily_limit_with_audit_and_cache():
    rules = FraudRules.load()
    repository = FraudConfigRepository(defaults=rules)
    tick = [100.0]
    cache = FraudConfigCache(repository, monotonic=lambda: tick[0], ttl_seconds=60)
    service = ConfiguredFraudService(repository, cache, clock=Clock())

    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from sqlalchemy.pool import StaticPool

    from app.shared.db import Base

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        account = _customer(session)
        payer = Principal(account.id, "customer")
        actor = uuid4()
        service.update_daily_limit(
            session, "basic", Decimal("4000.00"), actor=actor, reason="risk review"
        )
        session.flush()
        _payment(session, account.id, amount="3900.00")
        assert service.rejection_reason(session, payer, uuid4(), Decimal("200.00")) == (
            REASON_DAILY_LIMIT
        )
        audit = session.scalars(
            select(AuditEntry).where(AuditEntry.action == "ADMIN_LIMIT_CHANGED")
        ).all()
        assert len(audit) == 1
        assert audit[0].actor_id == actor
        assert audit[0].reason == "risk review"
    Base.metadata.drop_all(engine)
    engine.dispose()
