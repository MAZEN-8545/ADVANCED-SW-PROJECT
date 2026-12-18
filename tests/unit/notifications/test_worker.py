"""NotificationWorker scheduling and transaction contracts.

The worker polls on a configurable interval, dispatches through the existing
``NotificationService`` inside a session transaction, and cooperates with task
cancellation during FastAPI shutdown.
"""

from __future__ import annotations

import asyncio
from contextlib import suppress
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.notifications import worker as worker_module
from app.notifications.config import NotificationRules
from app.notifications.models import Notification, NotificationStatus
from app.notifications.observers import NotificationChannel
from app.shared.db import Base

NOW = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)


class FakeTransaction:
    def __init__(self, sessions: FakeSessionFactory) -> None:
        self._sessions = sessions

    def __enter__(self) -> object:
        self._sessions.begins += 1
        return self._sessions.session

    def __exit__(self, exc_type, exc, traceback) -> bool:
        if exc_type is None:
            self._sessions.commits += 1
        else:
            self._sessions.rollbacks += 1
        return False


class FakeSessionFactory:
    """Minimal sessionmaker double exposing ``begin()``."""

    def __init__(self) -> None:
        self.session = object()
        self.begins = 0
        self.commits = 0
        self.rollbacks = 0

    def begin(self) -> FakeTransaction:
        return FakeTransaction(self)


class RecordingService:
    """Records every ``dispatch_due`` invocation without touching the database."""

    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list[tuple[object, datetime | None, int]] = []

    def dispatch_due(self, session, now=None, limit=20) -> None:
        self.calls.append((session, now, limit))
        if self.error is not None:
            raise self.error


class MarkSentService:
    def __init__(self, notification_id: UUID) -> None:
        self.notification_id = notification_id

    def dispatch_due(self, session, now=None, limit=20) -> None:
        row = session.get(Notification, self.notification_id)
        assert row is not None
        row.status = NotificationStatus.SENT
        session.flush()


class FailingDispatchingService:
    def __init__(self, notification_id: UUID, error: Exception) -> None:
        self.notification_id = notification_id
        self.error = error

    def dispatch_due(self, session, now=None, limit=20) -> None:
        row = session.get(Notification, self.notification_id)
        assert row is not None
        row.status = NotificationStatus.SENT
        session.flush()
        raise self.error


@pytest.fixture()
def sqlite_sessions():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine, tables=[Notification.__table__])
    sessions = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    yield sessions
    Base.metadata.drop_all(engine, tables=[Notification.__table__])
    engine.dispose()


def _seed_pending_notification(sessions) -> UUID:
    notification_id = uuid4()
    with sessions.begin() as session:
        session.add(
            Notification(
                id=notification_id,
                notice_id=uuid4(),
                reference=uuid4(),
                recipient_account_id=uuid4(),
                channel=NotificationChannel.SMS,
                template_code="payment.completed",
                content="Payment completed",
                status=NotificationStatus.PENDING,
                attempt_count=0,
                last_attempt_at=None,
                next_retry_at=NOW,
                last_error=None,
                created_at=NOW,
            )
        )
    return notification_id


def _rules(
    *,
    worker_poll_seconds: int = 5,
    worker_batch_size: int = 7,
) -> NotificationRules:
    return NotificationRules(
        max_retries=3,
        retry_delays_minutes=(1, 5, 15),
        worker_poll_seconds=worker_poll_seconds,
        worker_batch_size=worker_batch_size,
    )


def _worker(
    service,
    *,
    sessions=None,
    rules: NotificationRules | None = None,
    clock=None,
):
    return worker_module.NotificationWorker(
        sessions=sessions if sessions is not None else FakeSessionFactory(),
        service=service,
        rules=rules if rules is not None else _rules(),
        clock=clock if clock is not None else (lambda: NOW),
    )


def test_run_once_calls_dispatch_due_exactly_once():
    service = RecordingService()
    worker = _worker(service)

    worker.run_once()

    assert len(service.calls) == 1


def test_run_once_passes_configured_worker_batch_size_as_dispatch_limit():
    service = RecordingService()
    worker = _worker(service, rules=_rules(worker_batch_size=7))

    worker.run_once()

    _, _, limit = service.calls[0]
    assert limit == 7


def test_run_once_passes_injected_clock_value_as_dispatch_now():
    service = RecordingService()
    worker = _worker(service, clock=lambda: NOW)

    worker.run_once()

    _, now, _ = service.calls[0]
    assert now == NOW


def test_run_once_uses_supplied_session_factory_and_transaction_boundary():
    service = RecordingService()
    sessions = FakeSessionFactory()
    worker = _worker(service, sessions=sessions)

    worker.run_once()

    assert sessions.begins == 1
    assert sessions.commits == 1
    assert service.calls[0][0] is sessions.session


def test_run_once_commits_transaction_on_success(sqlite_sessions):
    notification_id = _seed_pending_notification(sqlite_sessions)
    service = MarkSentService(notification_id)
    worker = _worker(service, sessions=sqlite_sessions)

    worker.run_once()

    with sqlite_sessions() as session:
        row = session.get(Notification, notification_id)
        assert row is not None
        assert row.status == NotificationStatus.SENT
        assert row.attempt_count == 0


def test_run_once_rolls_back_transaction_and_propagates_dispatch_exception(
    sqlite_sessions,
):
    notification_id = _seed_pending_notification(sqlite_sessions)
    service = FailingDispatchingService(notification_id, RuntimeError("dispatch failed"))
    worker = _worker(service, sessions=sqlite_sessions)

    with pytest.raises(RuntimeError, match="dispatch failed"):
        worker.run_once()

    with sqlite_sessions() as session:
        row = session.get(Notification, notification_id)
        assert row is not None
        assert row.status == NotificationStatus.PENDING
        assert row.attempt_count == 0


@pytest.mark.asyncio
async def test_run_waits_worker_poll_seconds_between_cycles(monkeypatch):
    delays: list[int] = []
    sleep_entered = asyncio.Event()
    release_sleep = asyncio.Event()

    async def fake_sleep(delay: int) -> None:
        delays.append(delay)
        sleep_entered.set()
        await release_sleep.wait()

    monkeypatch.setattr(worker_module.asyncio, "sleep", fake_sleep)
    service = RecordingService()
    worker = _worker(service, rules=_rules(worker_poll_seconds=5))
    task = asyncio.create_task(worker.run())

    try:
        await asyncio.wait_for(sleep_entered.wait(), timeout=1)
        assert delays == [5]
        assert len(service.calls) == 1
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


@pytest.mark.asyncio
async def test_run_stops_cleanly_through_task_cancellation(monkeypatch):
    sleep_entered = asyncio.Event()

    async def blocking_sleep(delay: int) -> None:
        sleep_entered.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(worker_module.asyncio, "sleep", blocking_sleep)
    service = RecordingService()
    worker = _worker(service)
    task = asyncio.create_task(worker.run())

    await asyncio.wait_for(sleep_entered.wait(), timeout=1)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task
    assert task.cancelled()
    assert len(service.calls) == 1
