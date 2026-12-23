"""BE-04 business rules; no real database, synthetic ticket data only."""
from datetime import UTC, datetime, timedelta

import pytest
from app.core.config import Settings
from app.core.enums import FailCode
from app.services.ticket_validator import CheckinWindow, validate_ticket
from pydantic import ValidationError

DEPARTURE = datetime(2026, 11, 20, 10, 0)
NOW = datetime(2026, 11, 20, 8, 0)


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        (datetime(2026, 11, 20, 6, 59, 59, 999999), FailCode.TICKET_TIME_INVALID),
        (datetime(2026, 11, 20, 7, 0), None),
        (datetime(2026, 11, 20, 9, 30), None),
        (datetime(2026, 11, 20, 9, 30, 0, 1), FailCode.TICKET_TIME_INVALID),
    ],
)
def test_agreed_default_window_includes_only_180_to_30_minutes(now, expected):
    assert validate_ticket(
        "CONFIRMED", DEPARTURE, now, CheckinWindow(), "ON_TIME"
    ) is expected
    settings = Settings(_env_file=None)
    configured = CheckinWindow(
        timedelta(hours=settings.checkin_opens_hours_before),
        timedelta(minutes=settings.checkin_closes_minutes_before),
    )
    assert validate_ticket("CONFIRMED", DEPARTURE, now, configured, "ON_TIME") is expected


@pytest.mark.parametrize("status", ["ON_TIME", "DELAYED", "BOARDING", " delayed "])
def test_allowed_flight_status_uses_current_departure(status):
    assert validate_ticket("CONFIRMED", DEPARTURE, NOW, CheckinWindow(), status) is None
    # A delay to 12:00 has not opened at 08:00; using the old 10:00 would accept.
    assert validate_ticket(
        "CONFIRMED", DEPARTURE.replace(hour=12), NOW, CheckinWindow(), status
    ) is FailCode.TICKET_TIME_INVALID


@pytest.mark.parametrize("status", [None, "", "UNKNOWN", "DEPARTED", 1, [], "CANCELLED"])
def test_unusable_flight_status_fails_closed(status):
    assert validate_ticket(
        "CONFIRMED", DEPARTURE, NOW, CheckinWindow(), status
    ) is FailCode.TICKET_INVALID_STATUS


@pytest.mark.parametrize("status", [None, "", "PENDING", "CHECKED_IN", 1, [], "CANCELLED"])
def test_only_confirmed_booking_can_continue(status):
    assert validate_ticket(
        status, DEPARTURE, NOW, CheckinWindow(), "ON_TIME"
    ) is FailCode.TICKET_INVALID_STATUS


@pytest.mark.parametrize("bad_time", [None, "2026-11-20T10:00:00", 0, datetime.min])
def test_unusable_departure_fails_closed(bad_time):
    assert validate_ticket(
        "CONFIRMED", bad_time, NOW, CheckinWindow(), "ON_TIME"
    ) is FailCode.TICKET_TIME_INVALID


@pytest.mark.parametrize("bad_now", [None, "2026-11-20T08:00:00", 0])
def test_unusable_current_time_fails_closed(bad_now):
    assert validate_ticket(
        "CONFIRMED", DEPARTURE, bad_now, CheckinWindow(), "ON_TIME"
    ) is FailCode.TICKET_TIME_INVALID


@pytest.mark.parametrize(
    "window",
    [
        CheckinWindow(timedelta(minutes=10), timedelta(minutes=30)),
        CheckinWindow(timedelta(hours=3), timedelta(minutes=-30)),
        CheckinWindow(None, timedelta(minutes=30)),
    ],
)
def test_invalid_window_fails_closed(window):
    assert validate_ticket(
        "CONFIRMED", DEPARTURE, NOW, window, "ON_TIME"
    ) is FailCode.TICKET_TIME_INVALID


def test_naive_vietnam_and_aware_utc_are_same_instant():
    for now in [NOW, datetime(2026, 11, 20, 1, 0, tzinfo=UTC)]:
        assert validate_ticket("CONFIRMED", DEPARTURE, now, CheckinWindow(), "DELAYED") is None


def test_missing_flight_in_legacy_call_fails_closed():
    assert validate_ticket(
        "CONFIRMED", DEPARTURE, NOW, CheckinWindow()
    ) is FailCode.TICKET_INVALID_STATUS


@pytest.mark.parametrize("hours", [float("nan"), float("inf"), -3, 1e100])
def test_unusable_window_settings_rejected_before_service_conversion(hours):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, checkin_opens_hours_before=hours)


@pytest.mark.parametrize("minutes", [-30, 10**100])
def test_unusable_closing_settings_rejected_before_service_conversion(minutes):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, checkin_closes_minutes_before=minutes)
