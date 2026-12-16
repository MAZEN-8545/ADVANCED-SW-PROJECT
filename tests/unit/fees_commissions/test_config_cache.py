"""The 60-second in-process fee configuration cache (Slice F, FR-24).

The cache hides repository reads from the payment path. Writes made through this
process refresh it immediately; writes made by another process become visible when
the TTL expires.
"""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

from app.fees_commissions.cache import FeeConfigCache
from app.fees_commissions.config import CommissionRule, FeesRules, FixedRule

SESSION = object()


class FakeClock:
    def __init__(self, now: float = 100.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FakeRepository:
    def __init__(self, rules: FeesRules) -> None:
        self.rules = rules
        self.loads = 0
        self._lock = threading.Lock()

    def load(self, _session) -> FeesRules:
        with self._lock:
            self.loads += 1
        time.sleep(0.02)
        return self.rules


def _rules(amount: str = "2.50") -> FeesRules:
    return FeesRules(
        fees={"electricity": FixedRule(type="fixed", amount=Decimal(amount))},
        commission=CommissionRule(agent_share_of_fee=Decimal("0.40")),
    )


class TestTtl:
    def test_first_get_loads_once(self):
        repository = FakeRepository(_rules())
        cache = FeeConfigCache(repository, monotonic=FakeClock())

        cache.get(SESSION)

        assert repository.loads == 1

    def test_get_just_before_sixty_seconds_uses_the_cache(self):
        clock = FakeClock()
        repository = FakeRepository(_rules())
        cache = FeeConfigCache(repository, monotonic=clock)

        cache.get(SESSION)
        clock.advance(59.9)
        cache.get(SESSION)

        assert repository.loads == 1

    def test_get_at_sixty_seconds_reloads(self):
        clock = FakeClock()
        repository = FakeRepository(_rules())
        cache = FeeConfigCache(repository, monotonic=clock)

        cache.get(SESSION)
        clock.advance(60.0)
        cache.get(SESSION)

        assert repository.loads == 2

    def test_put_replaces_the_value_and_restarts_the_timer(self):
        clock = FakeClock()
        repository = FakeRepository(_rules())
        cache = FeeConfigCache(repository, monotonic=clock)
        replacement = _rules("3.00")

        cache.get(SESSION)
        clock.advance(30.0)
        cache.put(replacement)
        clock.advance(29.9)

        assert cache.get(SESSION) == replacement
        assert repository.loads == 1

    def test_invalidate_forces_the_next_get_to_reload(self):
        repository = FakeRepository(_rules())
        cache = FeeConfigCache(repository, monotonic=FakeClock())

        cache.get(SESSION)
        cache.invalidate()
        cache.get(SESSION)

        assert repository.loads == 2

    def test_concurrent_gets_share_one_load(self):
        repository = FakeRepository(_rules())
        cache = FeeConfigCache(repository, monotonic=FakeClock())
        barrier = threading.Barrier(8)

        def read():
            barrier.wait()
            return cache.get(SESSION)

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: read(), range(8)))

        assert results == [repository.rules] * 8
        assert repository.loads == 1
