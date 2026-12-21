"""Simulated SMS, Push and Email provider contracts for Notifications.

The providers complete delivery in-process without network calls or mutable
delivery state. Delivery attempts are observable through the module logger.
"""

import inspect
import logging
from uuid import uuid4

from app.notifications.observers import (
    DeliveryRequest,
    DeliveryResult,
    EmailObserver,
    EmailProvider,
    PushObserver,
    PushProvider,
    Recipient,
    SmsObserver,
    SmsProvider,
)

PROVIDER_LOGGER = "app.notifications.providers"


def _providers():
    from app.notifications import providers

    return providers


def _provider_log_records(caplog):
    return [record for record in caplog.records if record.name == PROVIDER_LOGGER]


def _log_messages(caplog) -> list[str]:
    return [record.getMessage() for record in _provider_log_records(caplog)]


def test_simulated_sms_provider_send_matches_protocol_signature():
    providers = _providers()

    protocol_parameters = list(inspect.signature(SmsProvider.send).parameters)
    provider_parameters = list(inspect.signature(providers.SimulatedSmsProvider.send).parameters)

    assert provider_parameters == protocol_parameters


def test_simulated_push_provider_send_matches_protocol_signature():
    providers = _providers()

    protocol_parameters = list(inspect.signature(PushProvider.send).parameters)
    provider_parameters = list(inspect.signature(providers.SimulatedPushProvider.send).parameters)

    assert provider_parameters == protocol_parameters


def test_simulated_email_provider_send_matches_protocol_signature():
    providers = _providers()

    protocol_parameters = list(inspect.signature(EmailProvider.send).parameters)
    provider_parameters = list(inspect.signature(providers.SimulatedEmailProvider.send).parameters)

    assert provider_parameters == protocol_parameters


def test_simulated_sms_provider_logs_delivery_target_and_message(caplog):
    providers = _providers()
    phone_number = "01000000001"
    message = "Your payment PL-1 was successful."
    caplog.clear()

    with caplog.at_level(logging.INFO, logger=PROVIDER_LOGGER):
        result = providers.SimulatedSmsProvider().send(phone_number, message)

    assert result is None
    records = _provider_log_records(caplog)
    assert len(records) == 1
    assert records[0].levelno == logging.INFO
    rendered = records[0].getMessage()
    assert "sms" in rendered.lower()
    assert phone_number in rendered
    assert message in rendered


def test_simulated_push_provider_logs_delivery_target_and_message(caplog):
    providers = _providers()
    account_id = uuid4()
    message = "Your payment PL-2 failed."
    caplog.clear()

    with caplog.at_level(logging.INFO, logger=PROVIDER_LOGGER):
        result = providers.SimulatedPushProvider().send(account_id, message)

    assert result is None
    records = _provider_log_records(caplog)
    assert len(records) == 1
    assert records[0].levelno == logging.INFO
    rendered = records[0].getMessage()
    assert "push" in rendered.lower()
    assert str(account_id) in rendered
    assert message in rendered


def test_simulated_sms_provider_delivers_through_sms_observer(caplog):
    providers = _providers()
    phone_number = "01000000002"
    message = "Your payment PL-3 is still being processed."
    observer = SmsObserver(providers.SimulatedSmsProvider())
    request = DeliveryRequest(
        content=message,
        recipient=Recipient(account_id=uuid4(), phone_number=phone_number),
    )
    caplog.clear()

    with caplog.at_level(logging.INFO, logger=PROVIDER_LOGGER):
        result = observer.deliver(request)

    assert result == DeliveryResult(delivered=True, error=None)
    assert any(phone_number in logged and message in logged for logged in _log_messages(caplog))


def test_simulated_push_provider_delivers_through_push_observer(caplog):
    providers = _providers()
    account_id = uuid4()
    message = "Your payment PL-4 failed. Reason: biller refused payment."
    observer = PushObserver(providers.SimulatedPushProvider())
    request = DeliveryRequest(
        content=message,
        recipient=Recipient(account_id=account_id),
    )
    caplog.clear()

    with caplog.at_level(logging.INFO, logger=PROVIDER_LOGGER):
        result = observer.deliver(request)

    assert result == DeliveryResult(delivered=True, error=None)
    assert any(str(account_id) in logged and message in logged for logged in _log_messages(caplog))


def test_simulated_email_provider_logs_delivery_target_and_message(caplog):
    providers = _providers()
    email = "customer@example.test"
    message = "Your payment PL-5 was successful."
    caplog.clear()

    with caplog.at_level(logging.INFO, logger=PROVIDER_LOGGER):
        result = providers.SimulatedEmailProvider().send(email, message)

    assert result is None
    records = _provider_log_records(caplog)
    assert len(records) == 1
    assert records[0].levelno == logging.INFO
    rendered = records[0].getMessage()
    assert "email" in rendered.lower()
    assert email in rendered
    assert message in rendered


def test_simulated_email_provider_delivers_through_email_observer(caplog):
    providers = _providers()
    email = "customer@example.test"
    message = "Your payment PL-6 is still being processed."
    observer = EmailObserver(providers.SimulatedEmailProvider())
    request = DeliveryRequest(
        content=message,
        recipient=Recipient(account_id=uuid4(), email=email),
    )
    caplog.clear()

    with caplog.at_level(logging.INFO, logger=PROVIDER_LOGGER):
        result = observer.deliver(request)

    assert result == DeliveryResult(delivered=True, error=None)
    assert any(email in logged and message in logged for logged in _log_messages(caplog))
