"""PostgreSQL integration: PaymentWorker hands outbox notices to real Notifications.

Payment Processing owns the outbox and handoff transaction. Notifications owns
persisting delivery work and dispatching SMS/Push through injected boundaries.
Only non-Notifications owner ports are transaction-aware test doubles from the
existing payment integration fixture.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.accounts_wallet.models import AccountKind, Customer, VerificationLevel
from app.main import build_payment_service
from app.notifications.models import Notification, NotificationStatus
from app.notifications.observers import NotificationChannel
from app.notifications.providers import SimulatedSmsProvider
from app.notifications.worker import NotificationWorker
from app.payment_processing import retries as payment_retries
from app.payment_processing.models import NotificationOutbox, Payment
from app.payment_processing.records import support_details
from app.payment_processing.retries import PaymentWorker
from app.payment_processing.state import PaymentStatus
from app.shared.audit import AuditEntry
from tests.integration.test_payment_processing import CUSTOMER, payment_env  # noqa: F401

PHONE_NUMBER = "+201000000101"


@pytest.fixture
def notification_env(payment_env):  # noqa: F811
    env = payment_env
    with env.sessions.begin() as session:
        session.add(
            Customer(
                id=CUSTOMER.account_id,
                kind=AccountKind.CUSTOMER,
                display_name="Notification Customer",
                phone_number=PHONE_NUMBER,
                email="notify@example.test",
                verification_level=VerificationLevel.BASIC,
            )
        )
    service, runtime = build_payment_service(
        env.sessions,
        auth=env.ports,
        catalog=env.ports,
        wallet=env.ports,
        fraud=env.ports,
        fees=env.ports,
        billers=env.biller,
        rules=env.service.rules,
        clock=lambda: env.clock.now,
    )
    return SimpleNamespace(
        sessions=env.sessions,
        ports=env.ports,
        biller=env.biller,
        clock=env.clock,
        runtime=runtime,
        service=service,
        worker=PaymentWorker(service),
    )


async def _complete_payment(env, key: str) -> Payment:
    inquiry = await env.service.inquire(
        CUSTOMER,
        "electroco",
        {"number": "12345678"},
        None,
    )
    payment = await env.service.confirm(CUSTOMER, inquiry.reference, key)
    assert payment.status is PaymentStatus.COMPLETED
    return payment


def _audit_actions(sessions, reference) -> set[str]:
    with sessions() as session:
        return set(
            session.scalars(
                select(AuditEntry.action).where(
                    AuditEntry.object_type == "payment",
                    AuditEntry.object_id == str(reference),
                )
            ).all()
        )


def _notifications_by_channel(sessions, reference):
    with sessions() as session:
        rows = session.scalars(
            select(Notification).where(Notification.reference == reference)
        ).all()
        return {row.channel: row for row in rows}


@pytest.mark.asyncio
async def test_payment_worker_hands_outbox_notice_to_real_notifications_and_dispatches(
    notification_env,
    caplog,
):
    env = notification_env
    payment = await _complete_payment(env, "notification-integrated")

    with env.sessions() as session:
        outbox = session.scalars(
            select(NotificationOutbox).where(NotificationOutbox.reference == payment.reference)
        ).all()
        assert len(outbox) == 1
        assert outbox[0].kind == "payment.completed"
        assert (
            session.scalars(
                select(Notification).where(Notification.reference == payment.reference)
            ).all()
            == []
        )
    assert "NOTIFICATION_QUEUED" in _audit_actions(env.sessions, payment.reference)
    assert "NOTIFICATION_HANDED_OFF" not in _audit_actions(env.sessions, payment.reference)

    await env.worker.run_once()

    with env.sessions() as session:
        assert session.scalars(select(NotificationOutbox)).all() == []
        rows = session.scalars(
            select(Notification).where(Notification.reference == payment.reference)
        ).all()
        assert len(rows) == 3
        assert {row.channel for row in rows} == {
            NotificationChannel.SMS,
            NotificationChannel.PUSH,
            NotificationChannel.EMAIL,
        }
        for row in rows:
            assert row.template_code == "payment.completed"
            assert row.content == f"Your payment {payment.reference} was successful."
            assert row.status is NotificationStatus.PENDING
            assert row.attempt_count == 0
            assert row.next_retry_at is not None
        assert session.get(Payment, payment.reference).status is PaymentStatus.COMPLETED
    assert "NOTIFICATION_HANDED_OFF" in _audit_actions(env.sessions, payment.reference)

    with caplog.at_level(logging.INFO, logger="app.notifications.providers"):
        env.runtime.worker.run_once()

    rows = _notifications_by_channel(env.sessions, payment.reference)
    assert len(rows) == 3
    for row in rows.values():
        assert row.status is NotificationStatus.SENT
        assert row.attempt_count == 1
        assert row.last_attempt_at is not None
        assert row.last_error is None
        assert row.next_retry_at is None
    assert PHONE_NUMBER in caplog.text
    assert str(CUSTOMER.account_id) in caplog.text
    assert "notify@example.test" in caplog.text

    with env.sessions() as session:
        payment_row = session.get(Payment, payment.reference)
        assert payment_row is not None
        assert payment_row.status is PaymentStatus.COMPLETED
        support = support_details(env.service, payment.reference)
    assert [entry["kind"] for entry in support["notifications"]] == ["payment.completed"]
    assert len(support["notifications"]) == 1
    channels = {channel["channel"]: channel for channel in support["notifications"][0]["channels"]}
    assert set(channels) == {"SMS", "PUSH", "EMAIL"}
    assert all(channel["status"] == "SENT" for channel in channels.values())
    assert all(channel["attempts"] == 1 for channel in channels.values())


@pytest.mark.asyncio
async def test_real_handoff_rolls_back_on_failure_and_retries_outbox(notification_env, monkeypatch):
    env = notification_env
    original_record_audit = payment_retries.record_audit

    def fail_handed_off(session, *args, **kwargs):
        if kwargs.get("action") == "NOTIFICATION_HANDED_OFF":
            raise RuntimeError("audit write failed")
        return original_record_audit(session, *args, **kwargs)

    monkeypatch.setattr(payment_retries, "record_audit", fail_handed_off)
    payment = await _complete_payment(env, "handoff-rollback")

    await env.worker.run_once()

    with env.sessions() as session:
        notifications = session.scalars(
            select(Notification).where(Notification.reference == payment.reference)
        ).all()
        assert notifications == []
        outbox = session.scalars(
            select(NotificationOutbox).where(NotificationOutbox.reference == payment.reference)
        ).all()
        assert len(outbox) == 1
        assert outbox[0].due_at == env.clock.now + timedelta(
            seconds=env.service.rules.payment_notification_retry_seconds
        )
        payment_row = session.get(Payment, payment.reference)
        assert payment_row is not None
        assert payment_row.status is PaymentStatus.COMPLETED
    actions = _audit_actions(env.sessions, payment.reference)
    assert "NOTIFICATION_HANDED_OFF" not in actions
    assert "NOTIFICATION_HANDOFF_FAILED" in actions

    monkeypatch.setattr(payment_retries, "record_audit", original_record_audit)
    env.clock.now += timedelta(
        seconds=env.service.rules.payment_notification_retry_seconds,
    )
    await env.worker.run_once()

    rows = _notifications_by_channel(env.sessions, payment.reference)
    assert set(rows) == {
        NotificationChannel.SMS,
        NotificationChannel.PUSH,
        NotificationChannel.EMAIL,
    }
    with env.sessions() as session:
        assert session.scalars(select(NotificationOutbox)).all() == []
    assert "NOTIFICATION_HANDED_OFF" in _audit_actions(env.sessions, payment.reference)


@pytest.mark.asyncio
async def test_hard_case_5_sms_provider_down_keeps_payment_completed_and_retries(
    notification_env,
    monkeypatch,
    caplog,
):
    env = notification_env
    original_send = SimulatedSmsProvider.send
    sms_calls: list[tuple[str, str]] = []

    def flaky_send(self, phone_number: str, message: str) -> None:
        sms_calls.append((phone_number, message))
        if len(sms_calls) == 1:
            raise RuntimeError("sms provider unavailable")
        original_send(self, phone_number, message)

    monkeypatch.setattr(SimulatedSmsProvider, "send", flaky_send)

    payment = await _complete_payment(env, "sms-provider-down")
    assert payment.status is PaymentStatus.COMPLETED
    await env.worker.run_once()
    assert sms_calls == []

    with caplog.at_level(logging.INFO, logger="app.notifications.providers"):
        env.runtime.worker.run_once()

    assert len(sms_calls) == 1
    assert sms_calls[0] == (
        PHONE_NUMBER,
        f"Your payment {payment.reference} was successful.",
    )
    rows = _notifications_by_channel(env.sessions, payment.reference)
    sms = rows[NotificationChannel.SMS]
    push = rows[NotificationChannel.PUSH]
    email = rows[NotificationChannel.EMAIL]
    assert sms.status is NotificationStatus.PENDING
    assert sms.attempt_count == 1
    assert sms.last_attempt_at is not None
    assert sms.last_error == "RuntimeError: sms provider unavailable"
    retry_at = sms.next_retry_at
    assert retry_at == sms.last_attempt_at + timedelta(minutes=1)
    assert push.status is NotificationStatus.SENT
    assert push.attempt_count == 1
    assert push.last_attempt_at is not None
    assert push.last_error is None
    assert push.next_retry_at is None
    assert email.status is NotificationStatus.SENT
    assert email.attempt_count == 1
    assert email.last_attempt_at is not None
    assert email.last_error is None
    assert email.next_retry_at is None
    with env.sessions() as session:
        payment_row = session.get(Payment, payment.reference)
        assert payment_row is not None
        assert payment_row.status is PaymentStatus.COMPLETED

    env.runtime.worker.run_once()
    assert len(sms_calls) == 1

    retry_worker = NotificationWorker(
        env.sessions,
        env.runtime.service,
        env.runtime.rules,
        clock=lambda: retry_at,
    )
    retry_worker.run_once()

    assert len(sms_calls) == 2
    rows = _notifications_by_channel(env.sessions, payment.reference)
    sms = rows[NotificationChannel.SMS]
    assert sms.status is NotificationStatus.SENT
    assert sms.attempt_count == 2
    assert sms.last_attempt_at == retry_at
    assert sms.last_error is None
    assert sms.next_retry_at is None
    with env.sessions() as session:
        payment_row = session.get(Payment, payment.reference)
        assert payment_row is not None
        assert payment_row.status is PaymentStatus.COMPLETED
