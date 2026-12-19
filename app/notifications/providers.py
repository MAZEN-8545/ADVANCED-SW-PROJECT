"""Simulated in-process SMS, Push and Email providers for Notifications."""

from __future__ import annotations

import logging
from uuid import UUID

log = logging.getLogger(__name__)


class SimulatedSmsProvider:
    """Stateless SMS provider that logs simulated deliveries."""

    def send(self, phone_number: str, message: str) -> None:
        log.info("Simulated SMS delivery to %s: %s", phone_number, message)


class SimulatedPushProvider:
    """Stateless Push provider that logs simulated deliveries."""

    def send(self, account_id: UUID, message: str) -> None:
        log.info("Simulated Push delivery to account %s: %s", account_id, message)


class SimulatedEmailProvider:
    """Stateless Email provider that logs simulated deliveries."""

    def send(self, email: str, message: str) -> None:
        log.info("Simulated Email delivery to %s: %s", email, message)
