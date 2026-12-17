"""NotificationService enqueue contracts (Slice 1).

Strict TDD: these tests define the enqueue contract before the production
implementation exists. ``enqueue`` only persists notification work; it does not
render once per channel, send messages, call observers/providers, or commit the
caller's SQLAlchemy session.
"""

import inspect
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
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
) -> NotificationService:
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
