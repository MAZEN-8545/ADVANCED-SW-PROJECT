"""Composition root for the Notifications runtime.

Other modules bind the returned graph at startup: Payment Processing consumes
``service`` as its ``NotificationPort`` and the application lifespan owns
``worker``. Construction performs no I/O, opens no session, and starts no task.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session, sessionmaker

from .config import NotificationRules
from .directory import RecipientDirectory
from .observers import EmailObserver, PushObserver, SmsObserver
from .providers import SimulatedEmailProvider, SimulatedPushProvider, SimulatedSmsProvider
from .service import NotificationService
from .templates import EnglishTemplateRenderer
from .worker import NotificationWorker


@dataclass(frozen=True)
class NotificationRuntime:
    """Notifications-owned objects assembled for one application process."""

    rules: NotificationRules
    service: NotificationService
    worker: NotificationWorker


def build_notification_runtime(
    sessions: sessionmaker[Session],
    recipient_directory: RecipientDirectory,
) -> NotificationRuntime:
    """Build the SMS/Push/Email notification graph using injected external boundaries."""
    rules = NotificationRules.load()
    service = NotificationService(
        renderer=EnglishTemplateRenderer(),
        observers=[
            SmsObserver(SimulatedSmsProvider()),
            PushObserver(SimulatedPushProvider()),
            EmailObserver(SimulatedEmailProvider()),
        ],
        recipient_directory=recipient_directory,
        rules=rules,
    )
    worker = NotificationWorker(
        sessions=sessions,
        service=service,
        rules=rules,
    )
    return NotificationRuntime(rules=rules, service=service, worker=worker)
