"""Notification retry configuration contracts.

The Notifications module owns loading and validating the ``notifications``
section of ``config/business_rules.yaml`` without modifying Payment Processing.
"""

from datetime import timedelta

import pytest

from app.notifications.config import NotificationRules


def test_notification_rules_load_max_retries_and_delays_from_yaml():
    rules = NotificationRules.load()

    assert rules.max_retries == 3
    assert rules.retry_delays_minutes == (1, 5, 15)
    assert rules.retry_delays == (
        timedelta(minutes=1),
        timedelta(minutes=5),
        timedelta(minutes=15),
    )


@pytest.mark.parametrize(
    ("max_retries", "delays"),
    [
        (3, [1, 5]),
        (-1, []),
        (2, [5, 5]),
        (2, [5, 1]),
        (2, [0, 5]),
    ],
)
def test_notification_rules_reject_invalid_configuration(tmp_path, max_retries, delays):
    path = tmp_path / "business_rules.yaml"
    path.write_text(
        "notifications:\n" f"  max_retries: {max_retries}\n" f"  retry_delays_minutes: {delays}\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError):
        NotificationRules.load(path)

#This controls how often the worker checks for notifications that need delivery 1 means check every second
def test_notification_rules_default_worker_poll_seconds_is_one():
    rules = NotificationRules.load()

    assert rules.worker_poll_seconds == 1

#This controls how many notifications the worker processes in one batch.
def test_notification_rules_default_worker_batch_size_is_twenty():
    rules = NotificationRules.load()

    assert rules.worker_batch_size == 20


def test_notification_rules_loads_explicit_worker_settings(tmp_path):
    path = tmp_path / "business_rules.yaml"
    path.write_text(
        "notifications:\n"
        "  max_retries: 3\n"
        "  retry_delays_minutes: [1, 5, 15]\n"
        "  worker_poll_seconds: 3\n"
        "  worker_batch_size: 7\n",
        encoding="utf-8",
    )

    rules = NotificationRules.load(path)

    assert rules.worker_poll_seconds == 3
    assert rules.worker_batch_size == 7


@pytest.mark.parametrize("worker_poll_seconds", [0, -1])
def test_notification_rules_rejects_non_positive_worker_poll_seconds(tmp_path, worker_poll_seconds):
    path = tmp_path / "business_rules.yaml"
    path.write_text(
        "notifications:\n"
        "  max_retries: 3\n"
        "  retry_delays_minutes: [1, 5, 15]\n"
        f"  worker_poll_seconds: {worker_poll_seconds}\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError):
        NotificationRules.load(path)


@pytest.mark.parametrize("worker_batch_size", [0, -1])
def test_notification_rules_rejects_non_positive_worker_batch_size(tmp_path, worker_batch_size):
    path = tmp_path / "business_rules.yaml"
    path.write_text(
        "notifications:\n"
        "  max_retries: 3\n"
        "  retry_delays_minutes: [1, 5, 15]\n"
        f"  worker_batch_size: {worker_batch_size}\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError):
        NotificationRules.load(path)
