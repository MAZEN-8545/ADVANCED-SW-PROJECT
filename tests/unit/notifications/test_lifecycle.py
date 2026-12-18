"""FastAPI lifecycle integration contracts for NotificationWorker."""

from __future__ import annotations

import asyncio
from contextlib import suppress

import pytest

from app import main as app_main
from app.main import create_app
from app.notifications.composition import NotificationRuntime


class BlockingWorker:
    """Fake background worker that records start, cancellation, and cleanup."""

    def __init__(self, *, hold_cancellation: bool = False) -> None:
        self._hold_cancellation = hold_cancellation
        self.started = asyncio.Event()
        self.cancelled = asyncio.Event()
        self.release_cleanup = asyncio.Event()
        self.finished = asyncio.Event()
        self.task: asyncio.Task[None] | None = None
        self.run_calls = 0

    async def run(self) -> None:
        self.run_calls += 1
        self.task = asyncio.current_task()
        self.started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            self.cancelled.set()
            if self._hold_cancellation:
                await self.release_cleanup.wait()
            self.finished.set()
            raise


@pytest.mark.asyncio
async def test_create_app_starts_supplied_notification_worker_during_startup():
    worker = BlockingWorker()
    application = create_app(notification_worker=worker)

    async with application.router.lifespan_context(application):
        await asyncio.wait_for(worker.started.wait(), timeout=1)
        assert worker.run_calls == 1


@pytest.mark.asyncio
async def test_shutdown_cancels_notification_worker_task():
    worker = BlockingWorker()
    application = create_app(notification_worker=worker)

    async with application.router.lifespan_context(application):
        await asyncio.wait_for(worker.started.wait(), timeout=1)

    assert worker.cancelled.is_set()
    assert worker.finished.is_set()


@pytest.mark.asyncio
async def test_shutdown_waits_for_notification_worker_task_to_finish():
    worker = BlockingWorker(hold_cancellation=True)
    application = create_app(notification_worker=worker)

    async def release_after_cancellation() -> None:
        await worker.cancelled.wait()
        await asyncio.sleep(0)
        worker.release_cleanup.set()

    releaser = asyncio.create_task(release_after_cancellation())
    try:
        async with application.router.lifespan_context(application):
            await asyncio.wait_for(worker.started.wait(), timeout=1)

        assert worker.finished.is_set()
    finally:
        releaser.cancel()
        with suppress(asyncio.CancelledError):
            await releaser


@pytest.mark.asyncio
async def test_lifespan_starts_normally_without_notification_worker(monkeypatch):
    created_tasks: list[object] = []
    original_create_task = asyncio.create_task

    def recording_create_task(coro, *args, **kwargs):
        created_tasks.append(coro)
        return original_create_task(coro, *args, **kwargs)

    monkeypatch.setattr(app_main.asyncio, "create_task", recording_create_task)
    application = create_app()

    async with application.router.lifespan_context(application):
        pass

    assert created_tasks == []


@pytest.mark.asyncio
async def test_payment_worker_startup_and_shutdown_remain_unchanged(monkeypatch):
    payment_service = object()
    seen_services: list[object] = []
    payment_worker = BlockingWorker()

    def build_payment_worker(service):
        seen_services.append(service)
        return payment_worker

    monkeypatch.setattr(app_main, "PaymentWorker", build_payment_worker)
    application = create_app(payment_service=payment_service)

    async with application.router.lifespan_context(application):
        await asyncio.wait_for(payment_worker.started.wait(), timeout=1)
        assert payment_worker.run_calls == 1

    assert seen_services == [payment_service]
    assert payment_worker.cancelled.is_set()
    assert payment_worker.finished.is_set()


@pytest.mark.asyncio
async def test_payment_and_notification_workers_run_together_without_interference(monkeypatch):
    payment_worker = BlockingWorker()
    notification_worker = BlockingWorker()

    def build_payment_worker(_service):
        return payment_worker

    monkeypatch.setattr(app_main, "PaymentWorker", build_payment_worker)
    application = create_app(
        payment_service=object(),
        notification_worker=notification_worker,
    )

    async with application.router.lifespan_context(application):
        await asyncio.wait_for(payment_worker.started.wait(), timeout=1)
        await asyncio.wait_for(notification_worker.started.wait(), timeout=1)
        assert payment_worker.run_calls == 1
        assert notification_worker.run_calls == 1
        assert payment_worker.task is not notification_worker.task

    assert payment_worker.cancelled.is_set()
    assert notification_worker.cancelled.is_set()
    assert payment_worker.finished.is_set()
    assert notification_worker.finished.is_set()


@pytest.mark.asyncio
async def test_create_app_starts_payment_and_runtime_notification_workers(monkeypatch):
    payment_worker = BlockingWorker()
    notification_worker = BlockingWorker()
    runtime = NotificationRuntime(
        rules=object(),
        service=object(),
        worker=notification_worker,
    )

    def build_payment_worker(_service):
        return payment_worker

    monkeypatch.setattr(app_main, "PaymentWorker", build_payment_worker)
    application = create_app(
        payment_service=object(),
        notification_runtime=runtime,
    )

    async with application.router.lifespan_context(application):
        await asyncio.wait_for(payment_worker.started.wait(), timeout=1)
        await asyncio.wait_for(notification_worker.started.wait(), timeout=1)
        assert payment_worker.run_calls == 1
        assert notification_worker.run_calls == 1
        assert payment_worker.task is not notification_worker.task


@pytest.mark.asyncio
async def test_shutdown_cancels_and_awaits_payment_and_runtime_notification_workers(monkeypatch):
    payment_worker = BlockingWorker(hold_cancellation=True)
    notification_worker = BlockingWorker(hold_cancellation=True)
    runtime = NotificationRuntime(
        rules=object(),
        service=object(),
        worker=notification_worker,
    )

    def build_payment_worker(_service):
        return payment_worker

    monkeypatch.setattr(app_main, "PaymentWorker", build_payment_worker)
    application = create_app(
        payment_service=object(),
        notification_runtime=runtime,
    )

    async def release_after_cancellation() -> None:
        await payment_worker.cancelled.wait()
        await notification_worker.cancelled.wait()
        await asyncio.sleep(0)
        payment_worker.release_cleanup.set()
        notification_worker.release_cleanup.set()

    releaser = asyncio.create_task(release_after_cancellation())
    try:
        async with application.router.lifespan_context(application):
            await asyncio.wait_for(payment_worker.started.wait(), timeout=1)
            await asyncio.wait_for(notification_worker.started.wait(), timeout=1)

        assert payment_worker.finished.is_set()
        assert notification_worker.finished.is_set()
    finally:
        releaser.cancel()
        with suppress(asyncio.CancelledError):
            await releaser


@pytest.mark.asyncio
async def test_create_app_uses_runtime_worker_without_building_duplicate(monkeypatch):
    payment_worker = BlockingWorker()
    runtime_worker = BlockingWorker()
    runtime = NotificationRuntime(
        rules=object(),
        service=object(),
        worker=runtime_worker,
    )

    def build_payment_worker(_service):
        return payment_worker

    def reject_duplicate_notification_worker(*_args, **_kwargs):
        pytest.fail("create_app must not construct another NotificationWorker")

    monkeypatch.setattr(app_main, "PaymentWorker", build_payment_worker)
    monkeypatch.setattr(app_main, "NotificationWorker", reject_duplicate_notification_worker)
    application = create_app(
        payment_service=object(),
        notification_runtime=runtime,
    )

    async with application.router.lifespan_context(application):
        await asyncio.wait_for(payment_worker.started.wait(), timeout=1)
        await asyncio.wait_for(runtime_worker.started.wait(), timeout=1)
        assert runtime.worker is runtime_worker
        assert runtime_worker.run_calls == 1
