"""Composition contracts for the Notifications runtime.

The production graph is built from injected persistence and directory boundaries;
Notifications must not import another module's ORM adapter.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.notifications.config import NotificationRules
from app.notifications.observers import (
    NotificationChannel,
    PushObserver,
    Recipient,
    SmsObserver,
)
from app.notifications.providers import SimulatedPushProvider, SimulatedSmsProvider
from app.notifications.service import NotificationService
from app.notifications.templates import EnglishTemplateRenderer
from app.notifications.worker import NotificationWorker


class FakeRecipientDirectory:
    def lookup(self, _session, _account_id: UUID) -> Recipient | None:
        return None


def _sessions():
    engine = create_engine("sqlite://")
    return sessionmaker(bind=engine)


def _build_runtime(sessions, directory):
    from app.notifications.composition import build_notification_runtime

    return build_notification_runtime(sessions, directory)


def test_build_notification_runtime_accepts_sessions_and_injected_directory():
    sessions = _sessions()
    directory = FakeRecipientDirectory()

    runtime = _build_runtime(sessions, directory)

    assert isinstance(runtime.rules, NotificationRules)
    assert isinstance(runtime.service, NotificationService)
    assert isinstance(runtime.worker, NotificationWorker)
    assert runtime.service._recipient_directory is directory


def test_build_notification_runtime_loads_rules_and_shares_them_with_service_and_worker():
    runtime = _build_runtime(_sessions(), FakeRecipientDirectory())

    assert runtime.rules is runtime.service._rules
    assert runtime.rules is runtime.worker._rules
    assert runtime.rules.max_retries == 3
    assert runtime.rules.retry_delays_minutes == (1, 5, 15)


def test_build_notification_runtime_wires_english_renderer_and_simulated_channels():
    runtime = _build_runtime(_sessions(), FakeRecipientDirectory())
    service = runtime.service

    assert isinstance(service._renderer, EnglishTemplateRenderer)
    assert [type(observer) for observer in service._observers] == [SmsObserver, PushObserver]
    assert [observer.channel for observer in service._observers] == [
        NotificationChannel.SMS,
        NotificationChannel.PUSH,
    ]
    assert isinstance(service._observers[0]._provider, SimulatedSmsProvider)
    assert isinstance(service._observers[1]._provider, SimulatedPushProvider)


def test_build_notification_runtime_does_not_add_email_observer():
    runtime = _build_runtime(_sessions(), FakeRecipientDirectory())

    assert NotificationChannel.EMAIL not in {
        observer.channel for observer in runtime.service._observers
    }
    assert {observer.channel for observer in runtime.service._observers} == {
        NotificationChannel.SMS,
        NotificationChannel.PUSH,
    }


def test_build_notification_runtime_passes_exact_sessions_service_and_rules_to_worker():
    sessions = _sessions()

    runtime = _build_runtime(sessions, FakeRecipientDirectory())

    assert runtime.worker._sessions is sessions
    assert runtime.worker._service is runtime.service
    assert runtime.worker._rules is runtime.rules
