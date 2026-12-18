"""Observer Pattern contracts and failure isolation for Notifications.

Fake providers record every call and can be configured to fail so that the
observers can be verified without network or database access.
"""

import inspect
from dataclasses import FrozenInstanceError
from uuid import uuid4

import pytest

from app.notifications.observers import (
    DeliveryRequest,
    DeliveryResult,
    EmailObserver,
    NotificationChannel,
    NotificationObserver,
    PushObserver,
    Recipient,
    SmsObserver,
)


class FakeSmsProvider:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list[tuple[str, str]] = []

    def send(self, phone_number: str, message: str) -> None:
        self.calls.append((phone_number, message))
        if self.error is not None:
            raise self.error


class FakePushProvider:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list[tuple[object, str]] = []

    def send(self, account_id: object, message: str) -> None:
        self.calls.append((account_id, message))
        if self.error is not None:
            raise self.error


class FakeEmailProvider:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list[tuple[str, str]] = []

    def send(self, email: str, message: str) -> None:
        self.calls.append((email, message))
        if self.error is not None:
            raise self.error


OBSERVER_PROVIDERS = [
    (SmsObserver, FakeSmsProvider),
    (PushObserver, FakePushProvider),
    (EmailObserver, FakeEmailProvider),
]


def _recipient_with_contacts() -> Recipient:
    return Recipient(
        account_id=uuid4(),
        phone_number="01000000001",
        email="customer@example.test",
    )


def test_notification_channel_values():
    assert [channel.value for channel in NotificationChannel] == ["SMS", "PUSH", "EMAIL"]


@pytest.mark.parametrize(
    ("observer_cls", "provider_cls", "expected"),
    [
        (SmsObserver, FakeSmsProvider, NotificationChannel.SMS),
        (PushObserver, FakePushProvider, NotificationChannel.PUSH),
        (EmailObserver, FakeEmailProvider, NotificationChannel.EMAIL),
    ],
)
def test_observers_declare_expected_channel(observer_cls, provider_cls, expected):
    observer = observer_cls(provider_cls())
    assert observer.channel == expected


@pytest.mark.parametrize(("observer_cls", "provider_cls"), OBSERVER_PROVIDERS)
def test_deliver_signature_matches_protocol(observer_cls, provider_cls):
    protocol_parameters = list(inspect.signature(NotificationObserver.deliver).parameters)
    observer_parameters = list(inspect.signature(observer_cls.deliver).parameters)
    assert observer_parameters == protocol_parameters


def test_sms_observer_sends_content_to_phone_number():
    provider = FakeSmsProvider()
    observer = SmsObserver(provider)
    request = DeliveryRequest(
        content="Your payment PL-1 was completed.",
        recipient=_recipient_with_contacts(),
    )

    result = observer.deliver(request)

    assert result.delivered is True
    assert result.error is None
    assert provider.calls == [("01000000001", "Your payment PL-1 was completed.")]


def test_push_observer_sends_content_to_account_uuid():
    provider = FakePushProvider()
    observer = PushObserver(provider)
    account_id = uuid4()
    request = DeliveryRequest(
        content="Your payment PL-1 was completed.",
        recipient=Recipient(account_id=account_id),
    )

    result = observer.deliver(request)

    assert result.delivered is True
    assert result.error is None
    assert provider.calls == [(account_id, "Your payment PL-1 was completed.")]


def test_email_observer_sends_content_to_email():
    provider = FakeEmailProvider()
    observer = EmailObserver(provider)
    request = DeliveryRequest(
        content="Your payment PL-1 was completed.",
        recipient=_recipient_with_contacts(),
    )

    result = observer.deliver(request)

    assert result.delivered is True
    assert result.error is None
    assert provider.calls == [("customer@example.test", "Your payment PL-1 was completed.")]


@pytest.mark.parametrize(("observer_cls", "provider_cls"), OBSERVER_PROVIDERS)
def test_provider_failure_is_returned_not_raised(observer_cls, provider_cls):
    provider = provider_cls(error=RuntimeError("provider down"))
    observer = observer_cls(provider)
    request = DeliveryRequest(
        content="Your payment PL-1 was completed.",
        recipient=_recipient_with_contacts(),
    )

    result = observer.deliver(request)

    assert result.delivered is False
    assert result.error is not None
    assert "RuntimeError" in result.error
    assert "provider down" in result.error
    assert len(provider.calls) == 1


@pytest.mark.parametrize("phone_number", [None, "", "   "])
def test_sms_observer_handles_missing_phone(phone_number):
    provider = FakeSmsProvider()
    observer = SmsObserver(provider)
    request = DeliveryRequest(
        content="Your payment PL-1 was completed.",
        recipient=Recipient(account_id=uuid4(), phone_number=phone_number),
    )

    result = observer.deliver(request)

    assert result.delivered is False
    assert result.error is not None
    assert "phone" in result.error.lower()
    assert provider.calls == []


@pytest.mark.parametrize("email", [None, "", "   "])
def test_email_observer_handles_missing_email(email):
    provider = FakeEmailProvider()
    observer = EmailObserver(provider)
    request = DeliveryRequest(
        content="Your payment PL-1 was completed.",
        recipient=Recipient(account_id=uuid4(), email=email),
    )

    result = observer.deliver(request)

    assert result.delivered is False
    assert result.error is not None
    assert "email" in result.error.lower()
    assert provider.calls == []


def test_value_objects_are_frozen():
    recipient = Recipient(account_id=uuid4(), phone_number="01000000001")
    request = DeliveryRequest(content="Your payment PL-1 was completed.", recipient=recipient)
    result = DeliveryResult(delivered=True)

    with pytest.raises(FrozenInstanceError):
        recipient.phone_number = "01000000002"
    with pytest.raises(FrozenInstanceError):
        request.content = "Other content"
    with pytest.raises(FrozenInstanceError):
        result.delivered = False
