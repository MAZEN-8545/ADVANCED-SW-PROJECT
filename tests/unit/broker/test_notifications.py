"""Relay and idempotent consumer behavior for the Payment notification bridge."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.broker.config import BrokerSettings
from app.broker.messages import PAYMENT_NOTIFICATION_REQUESTED, MessageEnvelope
from app.broker.models import BrokerProcessedMessage
from app.broker.notifications import (
    NotificationBrokerConsumerWorker,
    NotificationOutboxRelay,
)
from app.notifications.config import NotificationRules
from app.notifications.models import Notification
from app.notifications.observers import (
    EmailObserver,
    NotificationChannel,
    PushObserver,
    Recipient,
    SmsObserver,
)
from app.notifications.providers import (
    SimulatedEmailProvider,
    SimulatedPushProvider,
    SimulatedSmsProvider,
)
from app.notifications.service import NotificationService
from app.notifications.templates import EnglishTemplateRenderer
from app.payment_processing.models import BillInquiry, NotificationOutbox, Payment
from app.payment_processing.state import PaymentStatus
from app.shared.audit import AuditEntry
from app.shared.db import Base
from tests.unit.broker.fakes import InMemoryBroker

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
RECIPIENT_ID = uuid4()


class Directory:
    def __init__(self) -> None:
        self.recipient = Recipient(
            account_id=RECIPIENT_ID,
            phone_number="+201000000201",
            email="broker@example.test",
        )

    def lookup(self, _session, account_id):
        return self.recipient if account_id == RECIPIENT_ID else None


class FailingNotifications:
    def __init__(self, error: Exception) -> None:
        self.error = error
        self.calls = 0

    def enqueue(self, _session, _notice):
        self.calls += 1
        raise self.error

    def history(self, _session, _reference):
        return []


def _rules() -> NotificationRules:
    return NotificationRules(
        max_retries=3,
        retry_delays_minutes=(1, 5, 15),
        worker_poll_seconds=1,
        worker_batch_size=20,
    )


def _settings(**overrides) -> BrokerSettings:
    values = {
        "enabled": True,
        "url": "amqp://guest:guest@localhost:5672/%2F",
        "exchange": "paylink.events",
        "notification_routing_key": PAYMENT_NOTIFICATION_REQUESTED,
        "notification_queue": "paylink.notifications",
        "dead_letter_exchange": "paylink.dlx",
        "dead_letter_routing_key": "payment.notification.dead",
        "dead_letter_queue": "paylink.notifications.dlq",
    }
    values.update(overrides)
    return BrokerSettings(**values)


@pytest.fixture
def broker_env():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(
        engine,
        tables=[
            BillInquiry.__table__,
            Payment.__table__,
            NotificationOutbox.__table__,
            Notification.__table__,
            BrokerProcessedMessage.__table__,
            AuditEntry.__table__,
        ],
    )
    sessions = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    directory = Directory()
    notifications = NotificationService(
        renderer=EnglishTemplateRenderer(),
        observers=[
            SmsObserver(SimulatedSmsProvider()),
            PushObserver(SimulatedPushProvider()),
            EmailObserver(SimulatedEmailProvider()),
        ],
        recipient_directory=directory,
        rules=_rules(),
    )
    broker = InMemoryBroker()
    settings = _settings()
    clock = SimpleNamespace(now=NOW)
    relay = NotificationOutboxRelay(sessions, broker, settings, clock=lambda: clock.now)
    consumer = NotificationBrokerConsumerWorker(
        sessions,
        notifications,
        broker,
        settings,
        clock=lambda: clock.now,
    )
    yield SimpleNamespace(
        sessions=sessions,
        broker=broker,
        settings=settings,
        clock=clock,
        relay=relay,
        consumer=consumer,
        notifications=notifications,
        directory=directory,
    )
    relay.close()
    engine.dispose()


def _seed_notice(
    sessions,
    *,
    due_at: datetime = NOW,
    kind: str = "payment.completed",
    reason: str | None = "biller confirmed",
):
    reference = uuid4()
    inquiry_reference = uuid4()
    notice_id = uuid4()
    with sessions.begin() as session:
        session.add(
            BillInquiry(
                reference=inquiry_reference,
                payer_id=RECIPIENT_ID,
                service_id="electroco-prepaid",
                biller_code="ELECTROCO",
                customer_identifier="12345678",
                fields={"meter_number": "12345678"},
                customer_sets_amount=False,
                amount=Decimal("350.00"),
                fee=Decimal("2.50"),
                commission=Decimal("0.00"),
                expires_at=due_at + timedelta(minutes=10),
            )
        )
        session.add(
            Payment(
                reference=reference,
                payer_id=RECIPIENT_ID,
                inquiry_reference=inquiry_reference,
                idempotency_key=uuid4().hex,
                biller_code="ELECTROCO",
                biller_reference="bill-1",
                amount=Decimal("350.00"),
                fee=Decimal("2.50"),
                commission=Decimal("0.00"),
                status=PaymentStatus.COMPLETED,
                reason=reason,
                created_at=due_at,
                updated_at=due_at,
                query_attempts=0,
            )
        )
        session.flush()
        session.add(
            NotificationOutbox(
                id=notice_id,
                reference=reference,
                kind=kind,
                reason=reason,
                due_at=due_at,
            )
        )
    return SimpleNamespace(reference=reference, notice_id=notice_id)


def _audit_actions(sessions, reference) -> list[str]:
    with sessions() as session:
        return list(
            session.scalars(
                select(AuditEntry.action)
                .where(
                    AuditEntry.object_type == "payment",
                    AuditEntry.object_id == str(reference),
                )
                .order_by(AuditEntry.id)
            ).all()
        )


def _notifications(sessions, reference) -> list[Notification]:
    with sessions() as session:
        return list(
            session.scalars(select(Notification).where(Notification.reference == reference)).all()
        )


def test_relay_claims_publishes_and_marks_outbox_published(broker_env):
    env = broker_env
    seeded = _seed_notice(env.sessions)

    result = env.relay.run_once()

    assert result.claimed == 1
    assert result.published == 1
    assert result.failed == 0
    assert env.broker.ensure_calls == 1
    assert len(env.broker.published) == 1
    envelope, routing_key, headers = env.broker.published[0]
    assert isinstance(envelope, MessageEnvelope)
    assert envelope.id == seeded.notice_id
    assert envelope.type == PAYMENT_NOTIFICATION_REQUESTED
    assert envelope.payload.reference == seeded.reference
    assert envelope.payload.recipient == RECIPIENT_ID
    assert envelope.payload.kind == "payment.completed"
    assert envelope.payload.reason == "biller confirmed"
    assert routing_key == "payment.notification.requested"
    assert headers == {}
    assert env.broker.acked == []
    assert env.broker.rejected == []

    with env.sessions() as session:
        outbox = session.get(NotificationOutbox, seeded.notice_id)
        assert outbox is not None
        assert outbox.published_at == NOW.replace(tzinfo=None)
        assert outbox.publish_token is None
        assert outbox.publish_lease_until is None
        assert outbox.publish_attempts == 1
        assert outbox.last_publish_error is None
        assert session.scalars(select(Notification)).all() == []
    assert _audit_actions(env.sessions, seeded.reference) == ["NOTIFICATION_PUBLISHED"]

    assert env.relay.run_once().claimed == 0
    assert len(env.broker.published) == 1


def test_relay_failure_releases_claim_schedules_retry_and_audits(broker_env):
    env = broker_env
    seeded = _seed_notice(env.sessions)

    def fail_publish(_envelope, _routing_key, _headers):
        raise RuntimeError("broker down")

    env.broker.publish_hook = fail_publish
    result = env.relay.run_once()

    assert result.claimed == 1
    assert result.published == 0
    assert result.failed == 1
    with env.sessions() as session:
        outbox = session.get(NotificationOutbox, seeded.notice_id)
        assert outbox is not None
        assert outbox.published_at is None
        assert outbox.publish_token is None
        assert outbox.publish_lease_until is None
        assert outbox.publish_attempts == 1
        assert outbox.due_at == (NOW + timedelta(seconds=5)).replace(tzinfo=None)
        assert outbox.last_publish_error == "RuntimeError: broker down"
    assert _audit_actions(env.sessions, seeded.reference) == ["NOTIFICATION_HANDOFF_FAILED"]

    env.broker.publish_hook = None
    assert env.relay.run_once().claimed == 0

    env.clock.now = NOW + timedelta(seconds=5)
    retry = env.relay.run_once()

    assert retry.claimed == 1
    assert retry.published == 1
    with env.sessions() as session:
        outbox = session.get(NotificationOutbox, seeded.notice_id)
        assert outbox is not None
        assert outbox.published_at == env.clock.now.replace(tzinfo=None)
        assert outbox.publish_attempts == 2
        assert outbox.last_publish_error is None
    assert _audit_actions(env.sessions, seeded.reference) == [
        "NOTIFICATION_HANDOFF_FAILED",
        "NOTIFICATION_PUBLISHED",
    ]


def test_relay_honors_claim_lease_and_reclaims_after_expiry(broker_env):
    env = broker_env
    seeded = _seed_notice(env.sessions)

    claimed = env.relay._claim_due(NOW)

    assert len(claimed) == 1
    assert claimed[0].attempt == 1
    with env.sessions() as session:
        outbox = session.get(NotificationOutbox, seeded.notice_id)
        assert outbox.publish_token == claimed[0].token
        assert outbox.publish_lease_until == (NOW + timedelta(seconds=30)).replace(tzinfo=None)
    assert env.relay.run_once().claimed == 0

    env.clock.now = NOW + timedelta(seconds=29)
    assert env.relay.run_once().claimed == 0

    env.clock.now = NOW + timedelta(seconds=31)
    result = env.relay.run_once()

    assert result.claimed == 1
    assert result.published == 1
    with env.sessions() as session:
        outbox = session.get(NotificationOutbox, seeded.notice_id)
        assert outbox is not None
        assert outbox.publish_attempts == 2
        assert outbox.published_at == env.clock.now.replace(tzinfo=None)
        assert outbox.publish_token is None


def test_consumer_enqueues_notifications_deletes_outbox_and_audits(broker_env):
    env = broker_env
    seeded = _seed_notice(env.sessions)
    env.relay.run_once()

    result = env.consumer.run_once()

    assert result.received == 1
    assert result.processed == 1
    assert result.duplicates == 0
    assert result.retried == 0
    assert result.dead_lettered == 0
    assert len(env.broker.acked) == 1
    assert env.broker.rejected == []
    rows = _notifications(env.sessions, seeded.reference)
    assert len(rows) == 3
    assert {row.channel for row in rows} == {
        NotificationChannel.SMS,
        NotificationChannel.PUSH,
        NotificationChannel.EMAIL,
    }
    assert {row.notice_id for row in rows} == {seeded.notice_id}
    assert {row.template_code for row in rows} == {"payment.completed"}
    assert {row.status.value for row in rows} == {"PENDING"}
    assert all(row.content == f"Your payment {seeded.reference} was successful." for row in rows)
    with env.sessions() as session:
        assert session.get(NotificationOutbox, seeded.notice_id) is None
        processed = session.get(BrokerProcessedMessage, seeded.notice_id)
        assert processed is not None
        assert processed.event_type == PAYMENT_NOTIFICATION_REQUESTED
        assert processed.processed_at == NOW.replace(tzinfo=None)
    assert _audit_actions(env.sessions, seeded.reference) == [
        "NOTIFICATION_PUBLISHED",
        "NOTIFICATION_HANDED_OFF",
    ]


def test_consumer_redelivery_is_idempotent(broker_env):
    env = broker_env
    seeded = _seed_notice(env.sessions)
    env.relay.run_once()
    envelope = env.broker.published[0][0]
    env.consumer.run_once()
    assert len(_notifications(env.sessions, seeded.reference)) == 3

    env.broker.publish(envelope, "payment.notification.requested")
    duplicate = env.consumer.run_once()

    assert duplicate.received == 1
    assert duplicate.duplicates == 1
    assert duplicate.processed == 0
    assert len(_notifications(env.sessions, seeded.reference)) == 3
    assert len(env.broker.acked) == 2
    assert _audit_actions(env.sessions, seeded.reference) == [
        "NOTIFICATION_PUBLISHED",
        "NOTIFICATION_HANDED_OFF",
    ]


def test_consumer_dead_letters_malformed_and_mismatched_messages(broker_env):
    env = broker_env
    env.broker.enqueue_raw(b"not-json")

    malformed = env.consumer.run_once(limit=1)

    assert malformed.received == 1
    assert malformed.dead_lettered == 1
    assert len(env.broker.dead_letters) == 1
    assert env.broker.rejected[0][1] is False
    assert env.broker.acked == []

    seeded = _seed_notice(env.sessions)
    envelope = MessageEnvelope(
        id=seeded.notice_id,
        type=PAYMENT_NOTIFICATION_REQUESTED,
        occurred_at=NOW,
        payload={
            "reference": seeded.reference,
            "recipient": RECIPIENT_ID,
            "kind": "payment.completed",
        },
    )
    env.broker.enqueue_raw(
        envelope.to_json().encode("utf-8"),
        message_id=uuid4(),
        event_type=PAYMENT_NOTIFICATION_REQUESTED,
    )

    mismatch = env.consumer.run_once(limit=1)

    assert mismatch.dead_lettered == 1
    assert len(env.broker.dead_letters) == 2
    assert env.broker.rejected[-1][1] is False
    with env.sessions() as session:
        assert session.get(BrokerProcessedMessage, seeded.notice_id) is None
    assert _notifications(env.sessions, seeded.reference) == []


def test_consumer_retries_with_header_then_dead_letters(broker_env):
    env = broker_env
    seeded = _seed_notice(env.sessions)
    env.relay.run_once()
    failing = FailingNotifications(RuntimeError("notifications unavailable"))
    consumer = NotificationBrokerConsumerWorker(
        env.sessions,
        failing,
        env.broker,
        env.settings,
        clock=lambda: env.clock.now,
    )

    first = consumer.run_once(limit=1)

    assert first.retried == 1
    assert first.dead_lettered == 0
    assert len(env.broker.acked) == 1
    assert env.broker.dead_letters == []
    assert env.broker.published[-1][2] == {"x-retry-count": "1"}
    with env.sessions() as session:
        assert session.get(BrokerProcessedMessage, seeded.notice_id) is None

    second = consumer.run_once(limit=1)
    assert second.retried == 1
    assert env.broker.published[-1][2] == {"x-retry-count": "2"}
    third = consumer.run_once(limit=1)
    assert third.retried == 1
    assert env.broker.published[-1][2] == {"x-retry-count": "3"}

    exhausted = consumer.run_once(limit=1)

    assert exhausted.dead_lettered == 1
    assert exhausted.retried == 0
    assert len(env.broker.dead_letters) == 1
    dead = env.broker.dead_letters[0]
    assert dead.message_id == seeded.notice_id
    assert dead.headers["x-retry-count"] == "3"
    assert env.broker.rejected[-1][1] is False
    assert failing.calls == 4
    assert _notifications(env.sessions, seeded.reference) == []
    with env.sessions() as session:
        assert session.get(BrokerProcessedMessage, seeded.notice_id) is None


def test_consumer_requeues_original_when_retry_publish_fails(broker_env):
    env = broker_env
    seeded = _seed_notice(env.sessions)
    env.relay.run_once()
    failing = FailingNotifications(RuntimeError("notifications unavailable"))
    consumer = NotificationBrokerConsumerWorker(
        env.sessions,
        failing,
        env.broker,
        env.settings,
        clock=lambda: env.clock.now,
    )

    def fail_retry_publish(_envelope, _routing_key, headers):
        if headers:
            raise RuntimeError("broker down")

    env.broker.publish_hook = fail_retry_publish
    result = consumer.run_once(limit=1)

    assert result.retried == 1
    assert env.broker.rejected[-1][1] is True
    assert env.broker.dead_letters == []
    with env.sessions() as session:
        assert session.get(BrokerProcessedMessage, seeded.notice_id) is None
    assert failing.calls == 1


def test_consumer_rejects_non_positive_batch_limit(broker_env):
    with pytest.raises(ValueError, match="positive"):
        broker_env.consumer.run_once(limit=0)
    with pytest.raises(ValueError, match="positive"):
        broker_env.consumer.run_once(limit=-1)
