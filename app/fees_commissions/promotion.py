"""Promotion windows for one biller, evaluated on the Cairo calendar (US-21).

A window is inclusive on both dates: the first second of ``start_date`` and the
last second of ``end_date`` (Africa/Cairo time) are inside the promotion. The
class is pure: no database, no framework, only ``date``/``datetime`` maths.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

# This creates a timezone object representing Cairo's timezone.
# Why do we need it?
# Imagine a promotion ends on December 20.
# A payment happens at:
# 2026-12-20 22:30 UTC --> UTC stands for Coordinated Universal Time.
# Cairo is UTC+2 at that date, so the local time is:
# 2026-12-21 00:30 Cairo
# The promotion has ended according to Cairo's calendar, even though the UTC date
# is still December 20. That is why the code uses Cairo's timezone rather than
# simply checking the UTC date.
CAIRO = ZoneInfo("Africa/Cairo")


# normalise_biller("electroco")
# "ELECTROCO"
def _normalise_biller(biller_code: str) -> str:
    """Return the comparison form of a biller code (upper-case, trimmed)."""
    if not isinstance(biller_code, str):
        raise TypeError(f"biller_code must be a str, not {type(biller_code).__name__}")
    normalised = biller_code.strip().upper()
    if not normalised:
        raise ValueError("biller_code must not be blank")
    return normalised


def _require_plain_date(value: date, label: str) -> date:
    """Bounds are calendar dates; a datetime would silently carry a time."""
    if not isinstance(value, date) or isinstance(value, datetime):
        raise TypeError(f"{label} must be a date, not {type(value).__name__}")
    return value


@dataclass(frozen=True)
class PromotionWindow:
    """One biller's inclusive promotion period on the Africa/Cairo calendar."""

    biller_code: str
    start_date: date
    end_date: date

    def __post_init__(self) -> None:
        object.__setattr__(self, "biller_code", _normalise_biller(self.biller_code))
        _require_plain_date(self.start_date, "start_date")
        _require_plain_date(self.end_date, "end_date")
        if self.start_date > self.end_date:
            raise ValueError("start_date must not be after end_date")

    def is_active(self, biller_code: str, at: datetime) -> bool:
        """True only for the promoted biller on a Cairo day inside the window."""
        if not isinstance(at, datetime):
            raise TypeError(f"at must be a datetime, not {type(at).__name__}")
        if at.tzinfo is None or at.utcoffset() is None:
            raise ValueError("at must be a timezone-aware datetime")
        if _normalise_biller(biller_code) != self.biller_code:
            return False
        local_date = at.astimezone(CAIRO).date()  # Convert to Cairo time and take the date part
        return self.start_date <= local_date <= self.end_date
