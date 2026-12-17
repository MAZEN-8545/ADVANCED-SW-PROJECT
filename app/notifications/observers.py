"""Observer Pattern interfaces and channel observers for Notifications."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol
from uuid import UUID


class NotificationChannel(StrEnum):
    SMS = "SMS"
    PUSH = "PUSH"
    EMAIL = "EMAIL"


# stores information about the person receiving the notification
@dataclass(frozen=True)
class Recipient:
    account_id: UUID
    phone_number: str | None = None
    email: str | None = None


# represents the notification we want to deliver.
@dataclass(frozen=True)
class DeliveryRequest:
    content: str
    recipient: Recipient


# represents the result after attempting delivery.
@dataclass(frozen=True)
class DeliveryResult:
    delivered: bool
    error: str | None = None


class SmsProvider(Protocol):
    def send(self, phone_number: str, message: str) -> None: ...


class PushProvider(Protocol):
    def send(self, account_id: UUID, message: str) -> None: ...


class EmailProvider(Protocol):
    def send(self, email: str, message: str) -> None: ...


class NotificationObserver(Protocol):
    channel: NotificationChannel

    def deliver(self, request: DeliveryRequest) -> DeliveryResult: ...


class SmsObserver:
    channel = NotificationChannel.SMS

    def __init__(self, provider: SmsProvider) -> None:
        self._provider = provider

    def deliver(self, request: DeliveryRequest) -> DeliveryResult:
        phone_number = request.recipient.phone_number
        if phone_number is None or not phone_number.strip():
            return DeliveryResult(delivered=False, error="recipient has no phone number")
        try:
            self._provider.send(phone_number, request.content)
        except Exception as exc:
            return DeliveryResult(delivered=False, error=f"{type(exc).__name__}: {exc}")
        return DeliveryResult(delivered=True)


class PushObserver:
    channel = NotificationChannel.PUSH

    def __init__(self, provider: PushProvider) -> None:
        self._provider = provider

    def deliver(self, request: DeliveryRequest) -> DeliveryResult:
        try:
            self._provider.send(request.recipient.account_id, request.content)
        except Exception as exc:
            return DeliveryResult(delivered=False, error=f"{type(exc).__name__}: {exc}")
        return DeliveryResult(delivered=True)


class EmailObserver:
    channel = NotificationChannel.EMAIL

    def __init__(self, provider: EmailProvider) -> None:
        self._provider = provider

    def deliver(self, request: DeliveryRequest) -> DeliveryResult:
        email = request.recipient.email
        if email is None or not email.strip():
            return DeliveryResult(delivered=False, error="recipient has no email")
        try:
            self._provider.send(email, request.content)
        except Exception as exc:
            return DeliveryResult(delivered=False, error=f"{type(exc).__name__}: {exc}")
        return DeliveryResult(delivered=True)
