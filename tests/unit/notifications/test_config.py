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
