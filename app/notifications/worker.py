"""Database-polling worker for due notification delivery."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool

from .config import NotificationRules
from .service import NotificationService

log = logging.getLogger(__name__)


def utc_now() -> datetime:
    return datetime.now(UTC)


class NotificationWorker:
    """Periodically dispatch due notifications inside bounded transactions."""

    def __init__(
        self,
        sessions: sessionmaker[Session],
        service: NotificationService,
        rules: NotificationRules,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._sessions = sessions
        self._service = service
        self._rules = rules
        self._clock = clock

    def run_once(self) -> None:
        now = self._clock()
        with self._sessions.begin() as session:
            self._service.dispatch_due(
                session,
                now=now,
                limit=self._rules.worker_batch_size,
            )

    async def run(self) -> None:
        while True:
            try:
                await run_in_threadpool(self.run_once)
            except Exception:
                log.exception("Notification worker cycle failed")
            await asyncio.sleep(self._rules.worker_poll_seconds)
