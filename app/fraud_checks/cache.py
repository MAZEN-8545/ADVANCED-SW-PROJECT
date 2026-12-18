"""In-process TTL cache for runtime fraud configuration (FR-24, 60 seconds)."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

from sqlalchemy.orm import Session

from .config import FraudRules
from .repository import FraudConfigRepository


class FraudConfigCache:
    """Memoise ``FraudRules`` for ``ttl_seconds`` (default 60 s)."""

    def __init__(
        self,
        repository: FraudConfigRepository,
        *,
        ttl_seconds: float = 60.0,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._repository = repository
        self._ttl_seconds = ttl_seconds
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._rules: FraudRules | None = None
        self._loaded_at: float | None = None

    def get(self, session: Session) -> FraudRules:
        with self._lock:
            now = self._monotonic()
            if (
                self._rules is None
                or self._loaded_at is None
                or now - self._loaded_at >= self._ttl_seconds
            ):
                self._rules = self._repository.load(session)
                self._loaded_at = now
            return self._rules

    def put(self, rules: FraudRules) -> None:
        with self._lock:
            self._rules = rules
            self._loaded_at = self._monotonic()

    def invalidate(self) -> None:
        with self._lock:
            self._rules = None
            self._loaded_at = None
