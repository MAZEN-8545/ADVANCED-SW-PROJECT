"""US-30 / FR-25: append-only audit trail shared by all modules."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.shared.audit import AuditEntry, AuditImmutableError, record_audit
from app.shared.db import Base


@pytest.fixture()
def session():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as audit_session:
        yield audit_session
    engine.dispose()


def test_record_audit_appends_who_when_why(session):
    actor = uuid4()
    happened = datetime(2026, 12, 14, 9, 30, tzinfo=UTC)
    record_audit(
        session,
        actor_id=actor,
        actor_role="support",
        action="REFUND_APPROVED",
        reason="duplicate bill",
        object_type="payment",
        object_id=uuid4(),
        details={"amount": "352.50"},
        occurred_at=happened,
    )
    session.commit()
    entry = session.scalars(select(AuditEntry)).one()
    assert entry.actor_id == actor
    assert entry.actor_role == "support"
    assert entry.action == "REFUND_APPROVED"
    assert entry.reason == "duplicate bill"
    assert entry.details == {"amount": "352.50"}
    assert entry.occurred_at.replace(tzinfo=UTC) == happened


def test_system_action_has_no_actor_id(session):
    record_audit(
        session,
        actor_id=None,
        actor_role="system",
        action="PAYMENT_COMPLETED",
        object_type="payment",
        object_id=uuid4(),
    )
    session.commit()
    entry = session.scalars(select(AuditEntry)).one()
    assert entry.actor_id is None
    assert entry.actor_role == "system"


def test_audit_entries_cannot_be_edited_through_the_application(session):
    record_audit(
        session,
        actor_id=None,
        actor_role="system",
        action="PAYMENT_COMPLETED",
        object_type="payment",
        object_id=uuid4(),
    )
    session.commit()
    entry = session.scalars(select(AuditEntry)).one()
    entry.action = "TAMPERED"
    with pytest.raises(AuditImmutableError):
        session.flush()
    session.rollback()


def test_audit_entries_cannot_be_deleted_through_the_application(session):
    record_audit(
        session,
        actor_id=None,
        actor_role="system",
        action="PAYMENT_COMPLETED",
        object_type="payment",
        object_id=uuid4(),
    )
    session.commit()
    entry = session.scalars(select(AuditEntry)).one()
    session.delete(entry)
    with pytest.raises(AuditImmutableError):
        session.flush()
    session.rollback()
