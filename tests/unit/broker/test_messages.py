"""Versioned broker envelope validation and round trips."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.broker.messages import (
    EVENT_VERSION,
    PAYMENT_NOTIFICATION_REQUESTED,
    MessageEnvelope,
    NotificationRequestedPayload,
)


def _envelope(**overrides):
    values = {
        "id": uuid4(),
        "type": PAYMENT_NOTIFICATION_REQUESTED,
        "version": EVENT_VERSION,
        "occurred_at": datetime(2026, 12, 19, 10, 30, tzinfo=UTC),
        "payload": NotificationRequestedPayload(
            reference=uuid4(),
            recipient=uuid4(),
            kind="payment.completed",
            reason="biller confirmed",
        ),
    }
    values.update(overrides)
    return MessageEnvelope(**values)


def test_envelope_json_roundtrip_preserves_ids_and_payload():
    envelope = _envelope()

    decoded = MessageEnvelope.from_json(envelope.to_json())

    assert decoded == envelope
    assert decoded.version == 1
    assert decoded.payload.kind == "payment.completed"


def test_envelope_rejects_unknown_fields_and_event_types():
    with pytest.raises(ValidationError):
        _envelope(extra_field="nope")
    with pytest.raises(ValidationError):
        _envelope(type="payment.completed")


def test_envelope_requires_aware_timestamp_and_known_version():
    with pytest.raises(ValidationError):
        _envelope(occurred_at=datetime(2026, 12, 19, 10, 30))
    with pytest.raises(ValidationError):
        _envelope(version=2)


def test_payload_rejects_unknown_fields_and_oversized_reason():
    with pytest.raises(ValidationError):
        NotificationRequestedPayload(
            reference=uuid4(),
            recipient=uuid4(),
            kind="payment.completed",
            reason="x" * 201,
        )
    with pytest.raises(ValidationError):
        NotificationRequestedPayload(
            reference=uuid4(),
            recipient=uuid4(),
            kind="payment.completed",
            extra="forbidden",
        )


def test_from_json_rejects_malformed_or_wrong_type_bodies():
    with pytest.raises(ValidationError):
        MessageEnvelope.from_json("{not json")
    with pytest.raises(ValidationError):
        MessageEnvelope.from_json('{"id": "not-a-uuid"}')
