"""Promotion window behaviour (US-21, decision A21).

A promotion belongs to exactly one biller, is inclusive on both dates, and is
evaluated on the Africa/Cairo calendar rather than on UTC.
"""

from dataclasses import FrozenInstanceError
from datetime import UTC, date, datetime, tzinfo
from zoneinfo import ZoneInfo

import pytest

from app.fees_commissions.promotion import PromotionWindow

CAIRO = ZoneInfo("Africa/Cairo")
START = date(2026, 12, 13)
END = date(2026, 12, 15)


def _window(start: date = START, end: date = END) -> PromotionWindow:
    """The ElectroCo campaign used by most tests."""
    return PromotionWindow(biller_code="ELECTROCO", start_date=start, end_date=end)


def _cairo(
    year: int, month: int, day: int, hour: int = 12, minute: int = 0, second: int = 0
) -> datetime:
    return datetime(year, month, day, hour, minute, second, tzinfo=CAIRO)


class _OffsetlessTZ(tzinfo):
    """A timezone object that exists but cannot anchor an instant."""

    def utcoffset(self, dt):
        return None

    def dst(self, dt):
        return None

    def tzname(self, dt):
        return None


class TestActiveDates:
    @pytest.mark.parametrize(
        "at",
        [
            _cairo(2026, 12, 13, 0, 0, 0),
            _cairo(2026, 12, 14, 12, 0, 0),
            _cairo(2026, 12, 15, 23, 59, 59),
        ],
        ids=["first-second", "middle-day", "last-second"],
    )
    def test_is_active_from_the_first_to_the_last_second(self, at):
        assert _window().is_active("ELECTROCO", at) is True

    @pytest.mark.parametrize(
        "at",
        [
            _cairo(2026, 12, 12, 23, 59, 59),
            _cairo(2026, 12, 16, 0, 0, 0),
        ],
        ids=["day-before", "day-after"],
    )
    def test_is_inactive_outside_the_window(self, at):
        assert _window().is_active("ELECTROCO", at) is False

    def test_supports_a_single_day_window(self):
        window = _window(start=date(2026, 12, 15), end=date(2026, 12, 15))
        assert window.is_active("ELECTROCO", _cairo(2026, 12, 15, 0, 0, 0)) is True
        assert window.is_active("ELECTROCO", _cairo(2026, 12, 14, 23, 59, 59)) is False


class TestBillerScope:
    def test_is_inactive_for_another_biller(self):
        assert _window().is_active("AQUACO", _cairo(2026, 12, 14)) is False

    def test_biller_match_ignores_case_and_surrounding_spaces(self):
        window = PromotionWindow(biller_code="  electroco ", start_date=START, end_date=END)
        assert window.is_active("ELECTROCO", _cairo(2026, 12, 14)) is True


class TestCairoCalendar:
    """Egypt is UTC+2 in winter and UTC+3 in summer (DST)."""

    def test_the_day_before_start_in_cairo_is_inactive_even_if_utc_is_still_the_day_before(self):
        at = datetime(2026, 12, 12, 21, 59, 59, tzinfo=UTC)
        assert _window().is_active("ELECTROCO", at) is False

    def test_cairo_midnight_starts_the_first_day(self):
        at = datetime(2026, 12, 12, 22, 0, 0, tzinfo=UTC)
        assert _window().is_active("ELECTROCO", at) is True

    def test_cairo_midnight_after_the_last_day_ends_the_window(self):
        at = datetime(2026, 12, 15, 22, 0, 0, tzinfo=UTC)
        assert _window().is_active("ELECTROCO", at) is False

    def test_summer_dst_offset_is_applied(self):
        # 2026-06-30 21:30 UTC is 2026-07-01 00:30 in Cairo (UTC+3).
        window = _window(start=date(2026, 7, 1), end=date(2026, 7, 1))
        at = datetime(2026, 6, 30, 21, 30, 0, tzinfo=UTC)
        assert window.is_active("ELECTROCO", at) is True

    def test_uses_the_cairo_date_not_the_original_utc_date(self):
        # 2026-12-13 22:30 UTC is already 2026-12-14 00:30 in Cairo (UTC+2),
        # so a one-day promotion on the 14th must be active.
        window = _window(start=date(2026, 12, 14), end=date(2026, 12, 14))
        at = datetime(2026, 12, 13, 22, 30, 0, tzinfo=UTC)
        assert window.is_active("ELECTROCO", at) is True


class TestValidation:
    def test_rejects_a_start_after_the_end(self):
        with pytest.raises(ValueError):
            _window(start=date(2026, 12, 16), end=date(2026, 12, 15))

    @pytest.mark.parametrize("biller_code", ["", "   "])
    def test_rejects_a_blank_biller(self, biller_code):
        with pytest.raises(ValueError):
            PromotionWindow(biller_code=biller_code, start_date=START, end_date=END)

    def test_rejects_a_non_string_biller_during_construction(self):
        with pytest.raises(TypeError):
            PromotionWindow(
                biller_code=None,  # type: ignore[arg-type]
                start_date=START,
                end_date=END,
            )

    @pytest.mark.parametrize(
        "bound", [datetime(2026, 12, 13, 0, 0, 0), "2026-12-13"], ids=["datetime", "string"]
    )
    def test_rejects_a_bound_that_is_not_a_plain_date(self, bound):
        with pytest.raises(TypeError):
            PromotionWindow(biller_code="ELECTROCO", start_date=bound, end_date=END)

    def test_rejects_a_naive_datetime(self):
        with pytest.raises(ValueError):
            _window().is_active("ELECTROCO", datetime(2026, 12, 14, 12, 0, 0))

    def test_rejects_a_timezone_without_a_usable_utc_offset(self):
        at = datetime(2026, 12, 14, 12, 0, 0, tzinfo=_OffsetlessTZ())
        with pytest.raises(ValueError):
            _window().is_active("ELECTROCO", at)

    def test_rejects_a_non_datetime_instant(self):
        with pytest.raises(TypeError):
            _window().is_active("ELECTROCO", "2026-12-14")  # type: ignore[arg-type]

    def test_rejects_a_non_string_biller_lookup(self):
        with pytest.raises(TypeError):
            _window().is_active(None, _cairo(2026, 12, 14))  # type: ignore[arg-type]


class TestImmutability:
    def test_biller_code_cannot_be_changed(self):
        window = _window()
        with pytest.raises(FrozenInstanceError):
            window.biller_code = "AQUACO"
