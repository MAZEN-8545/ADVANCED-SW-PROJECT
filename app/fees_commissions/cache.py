"""A small in-process TTL cache for fee configuration (Slice F, FR-24).

FastAPI runs synchronous endpoints on a thread pool, so the cache guards its
state with a lock. The monotonic clock is injectable to keep TTL tests exact.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

from sqlalchemy.orm import Session

from .config import FeesRules
from .repository import FeeConfigRepository


class FeeConfigCache:
    """Memoise the current ``FeesRules`` for ``ttl_seconds``."""

    def __init__(
        self,
        repository: FeeConfigRepository,
        *,
        ttl_seconds: float = 60.0,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._repository = repository
        self._ttl_seconds = ttl_seconds
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._rules: FeesRules | None = None
        self._loaded_at: float | None = None

    def get(self, session: Session) -> FeesRules:
        """Return fresh rules, reloading once the TTL has elapsed."""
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

    def put(self, rules: FeesRules) -> None:
        """Replace the cached document after a local save and restart the TTL."""
        with self._lock:
            self._rules = rules
            self._loaded_at = self._monotonic()

    def invalidate(self) -> None:
        """Discard the cached document so the next read reloads it."""
        with self._lock:
            self._rules = None
            self._loaded_at = None
