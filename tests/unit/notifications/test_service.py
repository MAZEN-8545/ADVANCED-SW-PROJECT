"""NotificationService enqueue contracts (Slice 1).

Strict TDD: these tests define the enqueue contract before the production
implementation exists. ``enqueue`` only persists notification work; it does not
render once per channel, send messages, call observers/providers, or commit the
caller's SQLAlchemy session.
"""

import inspect
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.notifications.models import Notification, NotificationStatus
from app.notifications.observers import (
    DeliveryRequest,
    DeliveryResult,
    NotificationChannel,
    PushObserver,
    SmsObserver,
)
from app.notifications.service import NotificationService
from app.notifications.templates import TemplateContext
from app.payment_processing.contracts import NotificationPort, PaymentNotice


class RecordingRenderer:
    """Template renderer that records every render call."""

    def __init__(self, content: str = "Rendered notification content") -> None:
        self.content = content
        self.calls: list[tuple[str, TemplateContext]] = []

    def render(self, template_code: str, context: TemplateContext) -> str:
        self.calls.append((template_code, context))
        return self.content


class RecordingObserver:
    """Observer that records delivery attempts without sending anything."""

    def __init__(self, channel: NotificationChannel) -> None:
        self.channel = channel
        self.deliveries: list[DeliveryRequest] = []

    def deliver(self, request: DeliveryRequest) -> DeliveryResult:
        self.deliveries.append(request)
        return DeliveryResult(delivered=True)


class FakeProvider:
    """Provider that records sends; usable by both SMS and Push observers."""

    def __init__(self) -> None:
        self.calls: list[tuple[object, str]] = []

    def send(self, target: object, message: str) -> None:
        self.calls.append((target, message))


class FakeDialect:
    def __init__(self, name: str) -> None:
        self.name = name


class FakeBind:
    def __init__(self, dialect_name: str) -> None:
        self.dialect = FakeDialect(dialect_name)


class RecordingSession:
    """Minimal session double for dialect, clock, and statement inspection tests."""

    def __init__(self, dialect_name: str) -> None:
        self.bind = FakeBind(dialect_name)
        self.scalar_calls = 0
        self.executed: list[object] = []

    def get_bind(self) -> FakeBind:
        return self.bind

    def scalar(self, statement):
        self.scalar_calls += 1
        return None

    def execute(self, statement):
        self.executed.append(statement)


@pytest.fixture()
def db_session():
    """Isolated in-memory SQLite session, matching the project's unit-test convention."""
    from app.shared.db import Base

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)

    with Session(engine) as session:
        yield session

    Base.metadata.drop_all(engine)
    engine.dispose()


def _notice(
    *,
    kind: str = "payment.completed",
    reason: str | None = "biller confirmed",
) -> PaymentNotice:
    return PaymentNotice(
        id=uuid4(),
        reference=uuid4(),
        recipient=uuid4(),
        kind=kind,
        reason=reason,
    )


def _service(
    *,
    renderer: RecordingRenderer | None = None,
    observers: list | None = None,
    clock=None,
) -> NotificationService:
    kwargs = {"clock": clock} if clock is not None else {}
    return NotificationService(
        renderer=renderer if renderer is not None else RecordingRenderer(),
        observers=(
            observers
            if observers is not None
            else [
                RecordingObserver(NotificationChannel.SMS),
                RecordingObserver(NotificationChannel.PUSH),
            ]
        ),
        **kwargs,
    )


def _rows(session: Session) -> list[Notification]:
    return list(session.scalars(select(Notification)))


def test_service_exposes_enqueue_signature_matching_notification_port():
    service_signature = inspect.signature(NotificationService.enqueue)
    port_signature = inspect.signature(NotificationPort.enqueue)

    assert list(service_signature.parameters) == list(port_signature.parameters)


def test_enqueue_creates_one_pending_row_per_configured_channel(db_session):
    service = _service()
    notice = _notice()

    service.enqueue(db_session, notice)

    rows = _rows(db_session)
    assert len(rows) == 2
    assert {row.channel for row in rows} == {
        NotificationChannel.SMS,
        NotificationChannel.PUSH,
    }
    assert all(row.status == NotificationStatus.PENDING for row in rows)


def test_enqueue_associates_rows_with_notice_reference_recipient_and_kind(db_session):
    service = _service()
    notice = _notice(kind="payment.completed", reason="biller confirmed")

    service.enqueue(db_session, notice)

    rows = _rows(db_session)
    assert len(rows) == 2
    for row in rows:
        assert row.notice_id == notice.id
        assert row.reference == notice.reference
        assert row.recipient_account_id == notice.recipient
        assert row.template_code == notice.kind


def test_enqueue_renders_once_and_stores_content_for_every_channel(db_session):
    renderer = RecordingRenderer(content="Your payment was successful.")
    service = _service(renderer=renderer)
    notice = _notice()

    service.enqueue(db_session, notice)

    assert len(renderer.calls) == 1
    template_code, context = renderer.calls[0]
    assert template_code == notice.kind
    assert context.reference == str(notice.reference)
    rows = _rows(db_session)
    assert len(rows) == 2
    assert all(row.content == renderer.content for row in rows)


def test_payment_failed_reason_is_passed_to_renderer(db_session):
    renderer = RecordingRenderer()
    service = _service(renderer=renderer)
    notice = _notice(kind="payment.failed", reason="Insufficient biller balance")

    service.enqueue(db_session, notice)

    assert len(renderer.calls) == 1
    _, context = renderer.calls[0]
    assert context.reason == "Insufficient biller balance"


@pytest.mark.parametrize(
    ("kind", "reason"),
    [
        ("payment.completed", "biller confirmed"),
        ("payment.unknown", "biller timeout"),
        ("payment.unknown", "biller unavailable"),
    ],
)
def test_technical_reason_is_not_passed_for_completed_or_unknown(db_session, kind, reason):
    renderer = RecordingRenderer()
    service = _service(renderer=renderer)
    notice = _notice(kind=kind, reason=reason)

    service.enqueue(db_session, notice)

    assert len(renderer.calls) == 1
    _, context = renderer.calls[0]
    assert context.reason is None


def test_enqueue_is_idempotent_for_same_notice_id(db_session):
    service = _service()
    notice = _notice()

    service.enqueue(db_session, notice)
    original_rows = _rows(db_session)
    original_ids = {row.id for row in original_rows}
    assert len(original_rows) == 2

    for row in original_rows:
        row.content = "preserved content"
    db_session.flush()

    service.enqueue(db_session, notice)

    rows_after = _rows(db_session)
    assert len(rows_after) == 2
    assert {row.id for row in rows_after} == original_ids
    assert all(row.content == "preserved content" for row in rows_after)


def test_enqueue_does_not_call_observers(db_session):
    observers = [
        RecordingObserver(NotificationChannel.SMS),
        RecordingObserver(NotificationChannel.PUSH),
    ]
    service = _service(observers=observers)

    service.enqueue(db_session, _notice())

    assert [observer.deliveries for observer in observers] == [[], []]


def test_enqueue_does_not_call_providers(db_session):
    sms_provider = FakeProvider()
    push_provider = FakeProvider()
    service = NotificationService(
        renderer=RecordingRenderer(),
        observers=[SmsObserver(sms_provider), PushObserver(push_provider)],
    )

    service.enqueue(db_session, _notice())

    assert sms_provider.calls == []
    assert push_provider.calls == []


def test_enqueue_does_not_commit_supplied_session(db_session, monkeypatch):
    commits: list[bool] = []
    monkeypatch.setattr(db_session, "commit", lambda: commits.append(True))
    service = _service()

    service.enqueue(db_session, _notice())

    assert commits == []
    db_session.rollback()
    assert _rows(db_session) == []


def test_enqueue_does_not_rollback_or_close_supplied_session(db_session, monkeypatch):
    rollbacks: list[bool] = []
    closes: list[bool] = []
    monkeypatch.setattr(db_session, "rollback", lambda: rollbacks.append(True))
    monkeypatch.setattr(db_session, "close", lambda: closes.append(True))
    service = _service()

    service.enqueue(db_session, _notice())

    assert rollbacks == []
    assert closes == []


@pytest.mark.parametrize("observers", [[], (), iter(())])
def test_service_rejects_empty_observer_collection(observers):
    with pytest.raises(ValueError, match=r"(?i)at least one observer"):
        NotificationService(renderer=RecordingRenderer(), observers=observers)


@pytest.mark.parametrize(
    ("dialect_name", "sqlalchemy_dialect"),
    [
        ("postgresql", postgresql.dialect()),
        ("sqlite", sqlite.dialect()),
    ],
)
def test_enqueue_supports_postgresql_and_sqlite_with_on_conflict(dialect_name, sqlalchemy_dialect):
    session = RecordingSession(dialect_name)
    service = _service()

    service.enqueue(session, _notice())

    assert len(session.executed) == 1
    statement_sql = str(session.executed[0].compile(dialect=sqlalchemy_dialect))
    assert "INSERT INTO notifications" in statement_sql
    assert "ON CONFLICT" in statement_sql
    assert "DO NOTHING" in statement_sql


@pytest.mark.parametrize("dialect_name", ["mysql", "oracle"])
def test_enqueue_rejects_unsupported_dialect_before_database_work(dialect_name):
    renderer = RecordingRenderer()
    session = RecordingSession(dialect_name)
    service = _service(renderer=renderer)

    with pytest.raises(NotImplementedError, match=rf"(?i)unsupported.*{dialect_name}"):
        service.enqueue(session, _notice())

    assert session.scalar_calls == 0
    assert session.executed == []
    assert renderer.calls == []


def test_enqueue_precheck_skips_rendering_for_duplicate_notice(db_session):
    renderer = RecordingRenderer()
    service = _service(renderer=renderer)
    notice = _notice()

    service.enqueue(db_session, notice)
    service.enqueue(db_session, notice)

    assert len(renderer.calls) == 1


def test_enqueue_database_conflict_protection_when_precheck_misses(db_session, monkeypatch):
    service = _service()
    notice = _notice()

    service.enqueue(db_session, notice)
    original_rows = _rows(db_session)
    original_ids = {row.id for row in original_rows}
    for row in original_rows:
        row.content = "preserved content"
    db_session.flush()

    monkeypatch.setattr(service, "_already_enqueued", lambda *args, **kwargs: False)

    service.enqueue(db_session, notice)

    rows_after = _rows(db_session)
    assert len(rows_after) == 2
    assert {row.id for row in rows_after} == original_ids
    assert all(row.content == "preserved content" for row in rows_after)


def test_enqueue_uses_injected_clock_with_timezone_aware_utc_timestamps():
    fixed = datetime(2026, 12, 17, 12, 30, tzinfo=UTC)
    clock_calls: list[bool] = []

    def clock() -> datetime:
        clock_calls.append(True)
        return fixed

    session = RecordingSession("sqlite")
    service = _service(clock=clock)

    service.enqueue(session, _notice())

    assert clock_calls == [True]
    assert len(session.executed) == 1
    params = session.executed[0].compile().params
    created = [value for key, value in params.items() if key.startswith("created_at_")]
    next_retry = [value for key, value in params.items() if key.startswith("next_retry_at_")]
    assert created == [fixed, fixed]
    assert next_retry == [fixed, fixed]
    assert all(
        value.tzinfo is not None and value.utcoffset() == timedelta(0)
        for value in created + next_retry
    )


def test_enqueue_default_clock_produces_timezone_aware_utc_timestamps():
    session = RecordingSession("sqlite")
    service = _service()
    before = datetime.now(UTC)

    service.enqueue(session, _notice())

    after = datetime.now(UTC)
    params = session.executed[0].compile().params
    timestamps = [
        value for key, value in params.items() if key.startswith(("created_at_", "next_retry_at_"))
    ]
    assert len(timestamps) == 4
    for value in timestamps:
        assert value.tzinfo is not None
        assert value.utcoffset() == timedelta(0)
        assert before <= value <= after


def test_enqueue_rejects_naive_clock_timestamp():
    session = RecordingSession("sqlite")
    service = _service(clock=lambda: datetime(2026, 12, 17, 12, 30))

    with pytest.raises(ValueError, match=r"(?i)timezone-aware"):
        service.enqueue(session, _notice())

    assert session.executed == []
