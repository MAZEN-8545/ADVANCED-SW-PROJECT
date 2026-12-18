"""NotificationService contracts for enqueue and due dispatch.

Strict TDD: ``enqueue`` persists notification work only; it must not send
messages, call observers/providers, or commit the caller's session.
``dispatch_due`` is a separate delivery operation that resolves recipient
contacts through the injected directory and calls the channel observers.
"""

import inspect
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.notifications.models import Notification, NotificationStatus
from app.notifications.observers import (
    DeliveryRequest,
    DeliveryResult,
    EmailObserver,
    NotificationChannel,
    PushObserver,
    Recipient,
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

    def __init__(
        self,
        channel: NotificationChannel,
        result: DeliveryResult | None = None,
    ) -> None:
        self.channel = channel
        self._result = result if result is not None else DeliveryResult(delivered=True)
        self.deliveries: list[DeliveryRequest] = []

    def deliver(self, request: DeliveryRequest) -> DeliveryResult:
        self.deliveries.append(request)
        return self._result


class FakeRecipientDirectory:
    """Read-only recipient directory fake keyed by account ID."""

    def __init__(self, recipients: dict[UUID, Recipient] | None = None) -> None:
        self.recipients = recipients if recipients is not None else {}
        self.calls: list[tuple[Session, UUID]] = []

    def lookup(self, session: Session, account_id: UUID) -> Recipient | None:
        self.calls.append((session, account_id))
        return self.recipients.get(account_id)


class FakeProvider:
    """Provider that records sends; usable by both SMS and Push observers."""

    def __init__(self) -> None:
        self.calls: list[tuple[object, str]] = []

    def send(self, target: object, message: str) -> None:
        self.calls.append((target, message))


class ScriptedProvider:
    """Provider that raises configured exceptions in call order."""

    def __init__(self, outcomes: list[Exception | None]) -> None:
        self.outcomes = list(outcomes)
        self.calls: list[tuple[object, str]] = []

    def send(self, target: object, message: str) -> None:
        self.calls.append((target, message))
        outcome = self.outcomes.pop(0)
        if outcome is not None:
            raise outcome


class FailingDirectory:
    """Directory that raises a configured exception instead of returning a recipient."""

    def __init__(self, error: Exception) -> None:
        self.error = error
        self.calls: list[tuple[Session, UUID]] = []

    def lookup(self, session: Session, account_id: UUID) -> Recipient | None:
        self.calls.append((session, account_id))
        raise self.error


class ExplodingObserver:
    """Observer whose deliver method raises an unexpected programming error."""

    channel = NotificationChannel.SMS

    def __init__(self) -> None:
        self.deliveries: list[DeliveryRequest] = []

    def deliver(self, request: DeliveryRequest) -> DeliveryResult:
        self.deliveries.append(request)
        raise RuntimeError("observer bug")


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


class EmptyScalarResult:
    def all(self):
        return []


class StatementRecordingSession:
    """Minimal session double capturing SELECT statements passed to ``scalars``."""

    def __init__(self) -> None:
        self.statements: list[object] = []
        self.flush_calls = 0

    def scalars(self, statement):
        self.statements.append(statement)
        return EmptyScalarResult()

    def flush(self) -> None:
        self.flush_calls += 1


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


NOW = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)


def _service(
    *,
    renderer: RecordingRenderer | None = None,
    observers: list | None = None,
    recipient_directory: FakeRecipientDirectory | None = None,
    clock=None,
    rules=None,
) -> NotificationService:
    kwargs = {}
    if clock is not None:
        kwargs["clock"] = clock
    if rules is not None:
        kwargs["rules"] = rules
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
        recipient_directory=(
            recipient_directory if recipient_directory is not None else FakeRecipientDirectory()
        ),
        **kwargs,
    )


def _rows(session: Session) -> list[Notification]:
    return list(session.scalars(select(Notification)))


def _seed_notification(
    session: Session,
    *,
    notice_id: UUID | None = None,
    reference: UUID | None = None,
    recipient_account_id: UUID | None = None,
    channel: NotificationChannel = NotificationChannel.SMS,
    template_code: str = "payment.completed",
    content: str = "Stored notification content",
    status: NotificationStatus = NotificationStatus.PENDING,
    next_retry_at: datetime | None = NOW,
    attempt_count: int = 0,
    last_attempt_at: datetime | None = None,
    last_error: str | None = None,
) -> Notification:
    row = Notification(
        id=uuid4(),
        notice_id=notice_id if notice_id is not None else uuid4(),
        reference=reference if reference is not None else uuid4(),
        recipient_account_id=(
            recipient_account_id if recipient_account_id is not None else uuid4()
        ),
        channel=channel,
        template_code=template_code,
        content=content,
        status=status,
        attempt_count=attempt_count,
        last_attempt_at=last_attempt_at,
        next_retry_at=next_retry_at,
        last_error=last_error,
        created_at=NOW,
    )
    session.add(row)
    session.flush()
    return row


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
        recipient_directory=FakeRecipientDirectory(),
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
        NotificationService(
            renderer=RecordingRenderer(),
            observers=observers,
            recipient_directory=FakeRecipientDirectory(),
        )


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


def test_dispatch_due_selects_due_notifications_with_for_update_skip_locked_on_postgresql():
    session = StatementRecordingSession()
    service = _service()

    service.dispatch_due(session, now=NOW)

    assert len(session.statements) == 1
    statement_sql = str(session.statements[0].compile(dialect=postgresql.dialect()))
    assert "FOR UPDATE" in statement_sql
    assert "SKIP LOCKED" in statement_sql


def test_dispatch_due_locking_applies_only_to_notification_selection_query():
    session = StatementRecordingSession()
    service = _service()

    service.dispatch_due(session, now=NOW)

    assert len(session.statements) == 1
    statement_sql = str(session.statements[0].compile(dialect=postgresql.dialect()))
    assert "FROM notifications" in statement_sql
    assert statement_sql.count("FOR UPDATE") == 1
    assert statement_sql.count("SKIP LOCKED") == 1


def test_dispatch_due_locked_selection_preserves_filters_ordering_and_batch_limit():
    session = StatementRecordingSession()
    service = _service()

    service.dispatch_due(session, now=NOW, limit=17)

    assert len(session.statements) == 1
    statement_sql = str(
        session.statements[0].compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )
    assert "FROM notifications" in statement_sql
    assert "WHERE notifications.status = 'PENDING'" in statement_sql
    assert "notifications.next_retry_at <= '2026-12-17 12:00:00+00:00'" in statement_sql
    assert "ORDER BY notifications.next_retry_at, notifications.id" in statement_sql
    assert "LIMIT 17" in statement_sql


def test_dispatch_due_locked_selection_excludes_terminal_statuses():
    session = StatementRecordingSession()
    service = _service()

    service.dispatch_due(session, now=NOW)

    assert len(session.statements) == 1
    statement_sql = str(
        session.statements[0].compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )
    assert "notifications.status = 'PENDING'" in statement_sql
    assert "SENT" not in statement_sql
    assert "UNDELIVERED" not in statement_sql


def test_dispatch_due_selects_only_pending_notifications_due_at_or_before_now(db_session):
    due_earlier = _seed_notification(
        db_session,
        channel=NotificationChannel.SMS,
        next_retry_at=NOW - timedelta(minutes=1),
    )
    due_now = _seed_notification(
        db_session,
        channel=NotificationChannel.SMS,
        next_retry_at=NOW,
    )
    observer = RecordingObserver(NotificationChannel.SMS)
    directory = FakeRecipientDirectory(
        {
            due_earlier.recipient_account_id: Recipient(
                account_id=due_earlier.recipient_account_id,
                phone_number="01000000001",
            ),
            due_now.recipient_account_id: Recipient(
                account_id=due_now.recipient_account_id,
                phone_number="01000000002",
            ),
        }
    )
    service = _service(observers=[observer], recipient_directory=directory)

    service.dispatch_due(db_session, now=NOW)

    assert len(observer.deliveries) == 2
    for row in (due_earlier, due_now):
        db_session.refresh(row)
        assert row.status == NotificationStatus.SENT


def test_dispatch_due_does_not_dispatch_future_notifications(db_session):
    future = _seed_notification(
        db_session,
        channel=NotificationChannel.SMS,
        next_retry_at=NOW + timedelta(seconds=1),
    )
    observer = RecordingObserver(NotificationChannel.SMS)
    directory = FakeRecipientDirectory(
        {
            future.recipient_account_id: Recipient(
                account_id=future.recipient_account_id,
                phone_number="01000000001",
            )
        }
    )
    service = _service(observers=[observer], recipient_directory=directory)

    service.dispatch_due(db_session, now=NOW)

    assert observer.deliveries == []
    db_session.refresh(future)
    assert future.status == NotificationStatus.PENDING
    assert future.attempt_count == 0


@pytest.mark.parametrize("status", [NotificationStatus.SENT, NotificationStatus.UNDELIVERED])
def test_dispatch_due_does_not_dispatch_sent_or_undelivered_notifications(db_session, status):
    row = _seed_notification(
        db_session,
        channel=NotificationChannel.SMS,
        status=status,
        next_retry_at=NOW - timedelta(minutes=1),
        attempt_count=1,
    )
    observer = RecordingObserver(NotificationChannel.SMS)
    directory = FakeRecipientDirectory(
        {
            row.recipient_account_id: Recipient(
                account_id=row.recipient_account_id,
                phone_number="01000000001",
            )
        }
    )
    service = _service(observers=[observer], recipient_directory=directory)

    service.dispatch_due(db_session, now=NOW)

    assert observer.deliveries == []
    db_session.refresh(row)
    assert row.status == status
    assert row.attempt_count == 1


def test_dispatch_due_respects_batch_limit(db_session):
    rows = [
        _seed_notification(
            db_session,
            channel=NotificationChannel.SMS,
            next_retry_at=NOW - timedelta(minutes=1),
        )
        for _ in range(3)
    ]
    observer = RecordingObserver(NotificationChannel.SMS)
    directory = FakeRecipientDirectory(
        {
            row.recipient_account_id: Recipient(
                account_id=row.recipient_account_id,
                phone_number="01000000001",
            )
            for row in rows
        }
    )
    service = _service(observers=[observer], recipient_directory=directory)

    service.dispatch_due(db_session, now=NOW, limit=2)

    assert len(observer.deliveries) == 2
    statuses = []
    for row in rows:
        db_session.refresh(row)
        statuses.append(row.status)
    assert statuses.count(NotificationStatus.SENT) == 2
    assert statuses.count(NotificationStatus.PENDING) == 1


def test_dispatch_due_calls_recipient_directory_with_session_and_account_id(db_session):
    account_id = uuid4()
    _seed_notification(
        db_session,
        channel=NotificationChannel.SMS,
        recipient_account_id=account_id,
        next_retry_at=NOW,
    )
    observer = RecordingObserver(NotificationChannel.SMS)
    directory = FakeRecipientDirectory(
        {
            account_id: Recipient(
                account_id=account_id,
                phone_number="01000000001",
            )
        }
    )
    service = _service(observers=[observer], recipient_directory=directory)

    service.dispatch_due(db_session, now=NOW)

    assert directory.calls == [(db_session, account_id)]


def test_dispatch_due_selects_observer_by_notification_channel(db_session):
    account_id = uuid4()
    notice_id = uuid4()
    reference = uuid4()
    sms_row = _seed_notification(
        db_session,
        notice_id=notice_id,
        reference=reference,
        recipient_account_id=account_id,
        channel=NotificationChannel.SMS,
        content="sms content",
        next_retry_at=NOW,
    )
    push_row = _seed_notification(
        db_session,
        notice_id=notice_id,
        reference=reference,
        recipient_account_id=account_id,
        channel=NotificationChannel.PUSH,
        content="push content",
        next_retry_at=NOW,
    )
    email_row = _seed_notification(
        db_session,
        notice_id=notice_id,
        reference=reference,
        recipient_account_id=account_id,
        channel=NotificationChannel.EMAIL,
        content="email content",
        next_retry_at=NOW,
    )
    sms_observer = RecordingObserver(NotificationChannel.SMS)
    push_observer = RecordingObserver(NotificationChannel.PUSH)
    email_observer = RecordingObserver(NotificationChannel.EMAIL)
    directory = FakeRecipientDirectory(
        {
            account_id: Recipient(
                account_id=account_id,
                phone_number="01000000001",
                email="customer@example.test",
            )
        }
    )
    service = _service(
        observers=[sms_observer, push_observer, email_observer],
        recipient_directory=directory,
    )

    service.dispatch_due(db_session, now=NOW)

    assert [request.content for request in sms_observer.deliveries] == ["sms content"]
    assert [request.content for request in push_observer.deliveries] == ["push content"]
    assert [request.content for request in email_observer.deliveries] == ["email content"]
    for row in (sms_row, push_row, email_row):
        db_session.refresh(row)
        assert row.status == NotificationStatus.SENT


def test_dispatch_due_builds_delivery_request_with_recipient_and_stored_content(db_session):
    account_id = uuid4()
    recipient = Recipient(
        account_id=account_id,
        phone_number="01000000001",
        email="customer@example.test",
    )
    _seed_notification(
        db_session,
        channel=NotificationChannel.SMS,
        recipient_account_id=account_id,
        content="Your payment PL-1 was successful.",
        next_retry_at=NOW,
    )
    observer = RecordingObserver(NotificationChannel.SMS)
    directory = FakeRecipientDirectory({account_id: recipient})
    service = _service(observers=[observer], recipient_directory=directory)

    service.dispatch_due(db_session, now=NOW)

    assert observer.deliveries == [
        DeliveryRequest(
            content="Your payment PL-1 was successful.",
            recipient=recipient,
        )
    ]


def test_dispatch_due_marks_successful_delivery_sent_and_records_attempt_metadata(db_session):
    earlier = NOW - timedelta(minutes=5)
    row = _seed_notification(
        db_session,
        channel=NotificationChannel.SMS,
        next_retry_at=NOW,
        attempt_count=1,
        last_attempt_at=earlier,
        last_error="previous error",
    )
    observer = RecordingObserver(NotificationChannel.SMS)
    directory = FakeRecipientDirectory(
        {
            row.recipient_account_id: Recipient(
                account_id=row.recipient_account_id,
                phone_number="01000000001",
            )
        }
    )
    service = _service(observers=[observer], recipient_directory=directory)

    service.dispatch_due(db_session, now=NOW)

    db_session.refresh(row)
    assert row.status == NotificationStatus.SENT
    assert row.attempt_count == 2
    assert row.last_attempt_at is not None
    assert row.last_attempt_at.replace(tzinfo=UTC) == NOW
    assert row.last_error is None
    assert row.next_retry_at is None


def test_dispatch_due_failed_channel_does_not_block_other_channels(db_session):
    account_id = uuid4()
    failed_row = _seed_notification(
        db_session,
        channel=NotificationChannel.SMS,
        recipient_account_id=account_id,
        next_retry_at=NOW,
    )
    successful_row = _seed_notification(
        db_session,
        channel=NotificationChannel.PUSH,
        recipient_account_id=account_id,
        next_retry_at=NOW,
    )
    sms_observer = RecordingObserver(
        NotificationChannel.SMS,
        result=DeliveryResult(delivered=False, error="RuntimeError: sms down"),
    )
    push_observer = RecordingObserver(NotificationChannel.PUSH)
    directory = FakeRecipientDirectory(
        {
            account_id: Recipient(
                account_id=account_id,
                phone_number="01000000001",
            )
        }
    )
    service = _service(
        observers=[sms_observer, push_observer],
        recipient_directory=directory,
    )

    service.dispatch_due(db_session, now=NOW)

    assert len(sms_observer.deliveries) == 1
    assert len(push_observer.deliveries) == 1
    db_session.refresh(failed_row)
    db_session.refresh(successful_row)
    assert failed_row.status == NotificationStatus.PENDING
    assert failed_row.attempt_count == 1
    assert failed_row.last_attempt_at is not None
    assert failed_row.last_attempt_at.replace(tzinfo=UTC) == NOW
    assert failed_row.last_error == "RuntimeError: sms down"
    assert successful_row.status == NotificationStatus.SENT


def test_dispatch_due_missing_account_uses_account_id_fallback_safely(db_session):
    account_id = uuid4()
    notice_id = uuid4()
    reference = uuid4()
    sms_row = _seed_notification(
        db_session,
        notice_id=notice_id,
        reference=reference,
        recipient_account_id=account_id,
        channel=NotificationChannel.SMS,
        content="Stored content",
        next_retry_at=NOW,
    )
    push_row = _seed_notification(
        db_session,
        notice_id=notice_id,
        reference=reference,
        recipient_account_id=account_id,
        channel=NotificationChannel.PUSH,
        content="Stored content",
        next_retry_at=NOW,
    )
    sms_provider = FakeProvider()
    push_provider = FakeProvider()
    service = _service(
        observers=[SmsObserver(sms_provider), PushObserver(push_provider)],
        recipient_directory=FakeRecipientDirectory(),
    )

    service.dispatch_due(db_session, now=NOW)

    assert sms_provider.calls == []
    assert push_provider.calls == [(account_id, "Stored content")]
    db_session.refresh(sms_row)
    db_session.refresh(push_row)
    assert sms_row.status == NotificationStatus.PENDING
    assert sms_row.attempt_count == 1
    assert sms_row.last_error is not None
    assert "phone" in sms_row.last_error.lower()
    assert push_row.status == NotificationStatus.SENT


def test_dispatch_due_missing_email_fails_safely_without_provider_call(db_session):
    account_id = uuid4()
    row = _seed_notification(
        db_session,
        channel=NotificationChannel.EMAIL,
        recipient_account_id=account_id,
        next_retry_at=NOW,
    )
    email_provider = FakeProvider()
    directory = FakeRecipientDirectory(
        {
            account_id: Recipient(
                account_id=account_id,
                phone_number="01000000001",
                email=None,
            )
        }
    )
    service = _service(
        observers=[EmailObserver(email_provider)],
        recipient_directory=directory,
    )

    service.dispatch_due(db_session, now=NOW)

    assert email_provider.calls == []
    db_session.refresh(row)
    assert row.status == NotificationStatus.PENDING
    assert row.attempt_count == 1
    assert row.last_error is not None
    assert "email" in row.last_error.lower()


def test_enqueue_does_not_call_provider_but_dispatch_due_does(db_session):
    account_id = uuid4()
    phone_number = "01000000001"
    provider = FakeProvider()
    directory = FakeRecipientDirectory(
        {
            account_id: Recipient(
                account_id=account_id,
                phone_number=phone_number,
            )
        }
    )
    service = _service(
        renderer=RecordingRenderer(content="Rendered message"),
        observers=[SmsObserver(provider)],
        recipient_directory=directory,
        clock=lambda: NOW,
    )
    notice = PaymentNotice(
        id=uuid4(),
        reference=uuid4(),
        recipient=account_id,
        kind="payment.completed",
        reason="biller confirmed",
    )

    service.enqueue(db_session, notice)

    assert provider.calls == []

    service.dispatch_due(db_session, now=NOW)

    assert provider.calls == [(phone_number, "Rendered message")]


@pytest.mark.parametrize("limit", [0, -1])
def test_dispatch_due_rejects_non_positive_limit(db_session, limit):
    row = _seed_notification(
        db_session,
        channel=NotificationChannel.SMS,
        next_retry_at=NOW,
    )
    observer = RecordingObserver(NotificationChannel.SMS)
    directory = FakeRecipientDirectory(
        {
            row.recipient_account_id: Recipient(
                account_id=row.recipient_account_id,
                phone_number="01000000001",
            )
        }
    )
    service = _service(observers=[observer], recipient_directory=directory)

    with pytest.raises(ValueError, match=r"(?i)positive"):
        service.dispatch_due(db_session, now=NOW, limit=limit)

    assert observer.deliveries == []
    db_session.refresh(row)
    assert row.status == NotificationStatus.PENDING
    assert row.attempt_count == 0


def test_dispatch_due_missing_observer_raises_value_error_before_any_delivery(db_session):
    account_id = uuid4()
    sms_row = _seed_notification(
        db_session,
        channel=NotificationChannel.SMS,
        recipient_account_id=account_id,
        next_retry_at=NOW,
    )
    push_row = _seed_notification(
        db_session,
        channel=NotificationChannel.PUSH,
        recipient_account_id=account_id,
        next_retry_at=NOW,
    )
    push_observer = RecordingObserver(NotificationChannel.PUSH)
    directory = FakeRecipientDirectory(
        {
            account_id: Recipient(
                account_id=account_id,
                phone_number="01000000001",
            )
        }
    )
    service = _service(observers=[push_observer], recipient_directory=directory)

    with pytest.raises(ValueError, match=r"(?i)no observer.*SMS"):
        service.dispatch_due(db_session, now=NOW)

    assert push_observer.deliveries == []
    for row in (sms_row, push_row):
        db_session.refresh(row)
        assert row.status == NotificationStatus.PENDING
        assert row.attempt_count == 0


def test_dispatch_due_continues_batch_after_provider_exception(db_session):
    account_id = uuid4()
    phone_number = "01000000001"
    failing_row = _seed_notification(
        db_session,
        channel=NotificationChannel.SMS,
        recipient_account_id=account_id,
        next_retry_at=NOW - timedelta(minutes=1),
    )
    succeeding_row = _seed_notification(
        db_session,
        channel=NotificationChannel.SMS,
        recipient_account_id=account_id,
        next_retry_at=NOW,
    )
    provider = ScriptedProvider([RuntimeError("provider down"), None])
    directory = FakeRecipientDirectory(
        {account_id: Recipient(account_id=account_id, phone_number=phone_number)}
    )
    service = _service(
        observers=[SmsObserver(provider)],
        recipient_directory=directory,
    )

    service.dispatch_due(db_session, now=NOW)

    assert provider.calls == [
        (phone_number, "Stored notification content"),
        (phone_number, "Stored notification content"),
    ]
    db_session.refresh(failing_row)
    db_session.refresh(succeeding_row)
    assert failing_row.status == NotificationStatus.PENDING
    assert failing_row.attempt_count == 1
    assert failing_row.last_attempt_at is not None
    assert failing_row.last_attempt_at.replace(tzinfo=UTC) == NOW
    assert failing_row.last_error == "RuntimeError: provider down"
    assert succeeding_row.status == NotificationStatus.SENT
    assert succeeding_row.attempt_count == 1
    assert succeeding_row.last_error is None
    assert succeeding_row.next_retry_at is None


@pytest.mark.parametrize(
    "error",
    [RuntimeError("directory bug"), SQLAlchemyError("database error")],
)
def test_dispatch_due_propagates_unexpected_directory_errors(db_session, error):
    row = _seed_notification(
        db_session,
        channel=NotificationChannel.SMS,
        next_retry_at=NOW,
    )
    observer = RecordingObserver(NotificationChannel.SMS)
    directory = FailingDirectory(error)
    service = _service(observers=[observer], recipient_directory=directory)

    with pytest.raises(type(error)) as exc_info:
        service.dispatch_due(db_session, now=NOW)

    assert exc_info.value is error
    assert observer.deliveries == []
    db_session.refresh(row)
    assert row.status == NotificationStatus.PENDING
    assert row.attempt_count == 0


def test_dispatch_due_propagates_unexpected_observer_errors(db_session):
    row = _seed_notification(
        db_session,
        channel=NotificationChannel.SMS,
        next_retry_at=NOW,
    )
    observer = ExplodingObserver()
    directory = FakeRecipientDirectory(
        {
            row.recipient_account_id: Recipient(
                account_id=row.recipient_account_id,
                phone_number="01000000001",
            )
        }
    )
    service = _service(observers=[observer], recipient_directory=directory)

    with pytest.raises(RuntimeError, match="observer bug"):
        service.dispatch_due(db_session, now=NOW)

    assert len(observer.deliveries) == 1
    db_session.refresh(row)
    assert row.status == NotificationStatus.PENDING
    assert row.attempt_count == 0


def _assert_iso_datetime(value: object, expected: datetime) -> None:
    assert isinstance(value, str)
    parsed = datetime.fromisoformat(value)
    assert parsed.replace(tzinfo=None) == expected.replace(tzinfo=None)


def test_service_exposes_history_signature_matching_notification_port():
    service_signature = inspect.signature(NotificationService.history)
    port_signature = inspect.signature(NotificationPort.history)

    assert list(service_signature.parameters) == list(port_signature.parameters)


def test_history_returns_empty_list_when_no_notifications_exist(db_session):
    service = _service()

    assert service.history(db_session, uuid4()) == []


def test_history_groups_channels_under_notice_with_status_and_attempt_details(db_session):
    reference = uuid4()
    notice_id = uuid4()
    last_attempt = NOW - timedelta(minutes=2)
    sms_row = _seed_notification(
        db_session,
        notice_id=notice_id,
        reference=reference,
        channel=NotificationChannel.SMS,
        template_code="payment.failed",
        status=NotificationStatus.SENT,
        attempt_count=2,
        last_attempt_at=last_attempt,
        last_error=None,
        next_retry_at=None,
    )
    push_row = _seed_notification(
        db_session,
        notice_id=notice_id,
        reference=reference,
        channel=NotificationChannel.PUSH,
        template_code="payment.failed",
        status=NotificationStatus.PENDING,
        attempt_count=1,
        last_attempt_at=NOW,
        last_error="RuntimeError: push down",
    )
    _seed_notification(
        db_session,
        notice_id=notice_id,
        reference=reference,
        channel=NotificationChannel.EMAIL,
        template_code="payment.failed",
        status=NotificationStatus.PENDING,
        attempt_count=0,
        last_attempt_at=None,
        last_error=None,
    )
    service = _service()

    history = service.history(db_session, reference)

    assert len(history) == 1
    entry = history[0]
    assert set(entry) == {"id", "kind", "channels"}
    assert entry["id"] == str(notice_id)
    assert entry["id"] != str(sms_row.id)
    assert entry["id"] != str(push_row.id)
    assert entry["kind"] == "payment.failed"

    channels = {channel["channel"]: channel for channel in entry["channels"]}
    assert len(entry["channels"]) == 3
    assert set(channels) == {"SMS", "PUSH", "EMAIL"}
    assert set(channels["SMS"]) == {
        "channel",
        "status",
        "attempts",
        "last_attempt_at",
        "last_error",
    }
    assert channels["SMS"]["channel"] == "SMS"
    assert channels["SMS"]["status"] == "SENT"
    assert channels["SMS"]["attempts"] == 2
    _assert_iso_datetime(channels["SMS"]["last_attempt_at"], last_attempt)
    assert channels["SMS"]["last_error"] is None
    assert channels["PUSH"]["channel"] == "PUSH"
    assert channels["PUSH"]["status"] == "PENDING"
    assert channels["PUSH"]["attempts"] == 1
    _assert_iso_datetime(channels["PUSH"]["last_attempt_at"], NOW)
    assert channels["PUSH"]["last_error"] == "RuntimeError: push down"
    assert channels["EMAIL"]["channel"] == "EMAIL"
    assert channels["EMAIL"]["status"] == "PENDING"
    assert channels["EMAIL"]["attempts"] == 0
    assert channels["EMAIL"]["last_attempt_at"] is None
    assert channels["EMAIL"]["last_error"] is None


def test_history_filters_notifications_by_supplied_reference(db_session):
    reference = uuid4()
    other_reference = uuid4()
    notice_id = uuid4()
    other_notice_id = uuid4()
    _seed_notification(
        db_session,
        notice_id=notice_id,
        reference=reference,
        channel=NotificationChannel.SMS,
    )
    _seed_notification(
        db_session,
        notice_id=other_notice_id,
        reference=other_reference,
        channel=NotificationChannel.SMS,
    )
    service = _service()

    history = service.history(db_session, reference)

    assert [entry["id"] for entry in history] == [str(notice_id)]
    assert service.history(db_session, uuid4()) == []


def test_history_keeps_distinct_notices_with_same_reference_separate(db_session):
    reference = uuid4()
    first_notice_id = uuid4()
    second_notice_id = uuid4()
    _seed_notification(
        db_session,
        notice_id=first_notice_id,
        reference=reference,
        channel=NotificationChannel.SMS,
        template_code="payment.unknown",
        attempt_count=0,
        last_attempt_at=None,
    )
    _seed_notification(
        db_session,
        notice_id=first_notice_id,
        reference=reference,
        channel=NotificationChannel.PUSH,
        template_code="payment.unknown",
        status=NotificationStatus.SENT,
        attempt_count=1,
        last_attempt_at=NOW,
        next_retry_at=None,
    )
    _seed_notification(
        db_session,
        notice_id=second_notice_id,
        reference=reference,
        channel=NotificationChannel.SMS,
        template_code="payment.completed",
        status=NotificationStatus.SENT,
        attempt_count=1,
        last_attempt_at=NOW,
        next_retry_at=None,
    )
    service = _service()

    history = service.history(db_session, reference)

    assert len(history) == 2
    entries = {entry["id"]: entry for entry in history}
    assert set(entries) == {str(first_notice_id), str(second_notice_id)}
    assert entries[str(first_notice_id)]["kind"] == "payment.unknown"
    assert {channel["channel"] for channel in entries[str(first_notice_id)]["channels"]} == {
        "SMS",
        "PUSH",
    }
    assert entries[str(second_notice_id)]["kind"] == "payment.completed"
    assert [channel["channel"] for channel in entries[str(second_notice_id)]["channels"]] == ["SMS"]


def test_dispatch_due_schedules_retry_after_failure_with_first_configured_delay(db_session):
    row = _seed_notification(
        db_session,
        channel=NotificationChannel.SMS,
        next_retry_at=NOW,
    )
    observer = RecordingObserver(
        NotificationChannel.SMS,
        result=DeliveryResult(delivered=False, error="RuntimeError: sms down"),
    )
    directory = FakeRecipientDirectory(
        {
            row.recipient_account_id: Recipient(
                account_id=row.recipient_account_id,
                phone_number="01000000001",
            )
        }
    )
    service = _service(observers=[observer], recipient_directory=directory)

    service.dispatch_due(db_session, now=NOW)

    assert len(observer.deliveries) == 1
    db_session.refresh(row)
    assert row.status == NotificationStatus.PENDING
    assert row.attempt_count == 1
    assert row.last_attempt_at is not None
    assert row.last_attempt_at.replace(tzinfo=UTC) == NOW
    assert row.last_error == "RuntimeError: sms down"
    assert row.next_retry_at is not None
    assert row.next_retry_at.replace(tzinfo=UTC) == NOW + timedelta(minutes=1)


def test_dispatch_due_respects_configured_retry_delays_and_undelivered_limit(db_session):
    from app.notifications.config import NotificationRules

    row = _seed_notification(
        db_session,
        channel=NotificationChannel.SMS,
        next_retry_at=NOW,
    )
    observer = RecordingObserver(
        NotificationChannel.SMS,
        result=DeliveryResult(delivered=False, error="RuntimeError: sms down"),
    )
    directory = FakeRecipientDirectory(
        {
            row.recipient_account_id: Recipient(
                account_id=row.recipient_account_id,
                phone_number="01000000001",
            )
        }
    )
    rules = NotificationRules(max_retries=2, retry_delays_minutes=(2, 7))
    service = _service(observers=[observer], recipient_directory=directory, rules=rules)

    service.dispatch_due(db_session, now=NOW)
    db_session.refresh(row)
    assert row.status == NotificationStatus.PENDING
    assert row.attempt_count == 1
    assert row.next_retry_at is not None
    assert row.next_retry_at.replace(tzinfo=UTC) == NOW + timedelta(minutes=2)

    service.dispatch_due(db_session, now=NOW + timedelta(minutes=1))
    assert len(observer.deliveries) == 1

    service.dispatch_due(db_session, now=NOW + timedelta(minutes=2))
    db_session.refresh(row)
    assert row.status == NotificationStatus.PENDING
    assert row.attempt_count == 2
    assert row.next_retry_at is not None
    assert row.next_retry_at.replace(tzinfo=UTC) == NOW + timedelta(minutes=9)

    service.dispatch_due(db_session, now=NOW + timedelta(minutes=9))
    db_session.refresh(row)
    assert row.status == NotificationStatus.UNDELIVERED
    assert row.attempt_count == 3
    assert row.next_retry_at is None
    assert row.last_error == "RuntimeError: sms down"
    assert len(observer.deliveries) == 3


def test_dispatch_due_reaches_undelivered_after_initial_attempt_plus_three_retries(db_session):
    row = _seed_notification(
        db_session,
        channel=NotificationChannel.SMS,
        next_retry_at=NOW,
    )
    observer = RecordingObserver(
        NotificationChannel.SMS,
        result=DeliveryResult(delivered=False, error="RuntimeError: sms down"),
    )
    directory = FakeRecipientDirectory(
        {
            row.recipient_account_id: Recipient(
                account_id=row.recipient_account_id,
                phone_number="01000000001",
            )
        }
    )
    service = _service(observers=[observer], recipient_directory=directory)

    service.dispatch_due(db_session, now=NOW)
    db_session.refresh(row)
    assert row.status == NotificationStatus.PENDING
    assert row.attempt_count == 1
    assert row.next_retry_at is not None
    assert row.next_retry_at.replace(tzinfo=UTC) == NOW + timedelta(minutes=1)

    second_attempt_at = NOW + timedelta(minutes=1)
    service.dispatch_due(db_session, now=second_attempt_at)
    db_session.refresh(row)
    assert row.status == NotificationStatus.PENDING
    assert row.attempt_count == 2
    assert row.next_retry_at is not None
    assert row.next_retry_at.replace(tzinfo=UTC) == second_attempt_at + timedelta(minutes=5)

    third_attempt_at = second_attempt_at + timedelta(minutes=5)
    service.dispatch_due(db_session, now=third_attempt_at)
    db_session.refresh(row)
    assert row.status == NotificationStatus.PENDING
    assert row.attempt_count == 3
    assert row.next_retry_at is not None
    assert row.next_retry_at.replace(tzinfo=UTC) == third_attempt_at + timedelta(minutes=15)

    fourth_attempt_at = third_attempt_at + timedelta(minutes=15)
    service.dispatch_due(db_session, now=fourth_attempt_at)
    db_session.refresh(row)
    assert row.status == NotificationStatus.UNDELIVERED
    assert row.attempt_count == 4
    assert row.next_retry_at is None
    assert row.last_attempt_at is not None
    assert row.last_attempt_at.replace(tzinfo=UTC) == fourth_attempt_at
    assert row.last_error == "RuntimeError: sms down"
    assert len(observer.deliveries) == 4

    service.dispatch_due(db_session, now=fourth_attempt_at + timedelta(hours=1))
    assert len(observer.deliveries) == 4
    db_session.refresh(row)
    assert row.status == NotificationStatus.UNDELIVERED
    assert row.attempt_count == 4


def test_dispatch_due_marks_sent_when_retry_succeeds(db_session):
    account_id = uuid4()
    phone_number = "01000000001"
    row = _seed_notification(
        db_session,
        channel=NotificationChannel.SMS,
        recipient_account_id=account_id,
        next_retry_at=NOW,
    )
    provider = ScriptedProvider([RuntimeError("provider down"), None])
    directory = FakeRecipientDirectory(
        {account_id: Recipient(account_id=account_id, phone_number=phone_number)}
    )
    service = _service(
        observers=[SmsObserver(provider)],
        recipient_directory=directory,
    )

    service.dispatch_due(db_session, now=NOW)
    db_session.refresh(row)
    assert row.status == NotificationStatus.PENDING
    assert row.attempt_count == 1
    assert row.last_error == "RuntimeError: provider down"

    service.dispatch_due(db_session, now=NOW + timedelta(minutes=1))
    db_session.refresh(row)
    assert row.status == NotificationStatus.SENT
    assert row.attempt_count == 2
    assert row.last_attempt_at is not None
    assert row.last_attempt_at.replace(tzinfo=UTC) == NOW + timedelta(minutes=1)
    assert row.last_error is None
    assert row.next_retry_at is None
    assert provider.calls == [
        (phone_number, "Stored notification content"),
        (phone_number, "Stored notification content"),
    ]
