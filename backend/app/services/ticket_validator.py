"""Kiểm tra vé: trạng thái đặt chỗ + thời gian làm thủ tục (TC06)."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from app.core.enums import FailCode

# Giờ Việt Nam (UTC+7). Dùng múi giờ cố định để không phụ thuộc gói tzdata trên Windows.
VN_TZ = timezone(timedelta(hours=7))

# NV01 xác nhận: booking_status chỉ có CONFIRMED và CANCELLED.
VALID_BOOKING_STATUSES = frozenset({"CONFIRMED"})

# Chuyến bay bị hủy thì vé không còn hiệu lực (Phụ lục 01 bước 2: kiểm tra trạng thái chuyến bay).
# Thiếu hoặc lạ cũng phải từ chối (fail-closed).
VALID_FLIGHT_STATUSES = frozenset({"ON_TIME", "DELAYED", "BOARDING"})

@dataclass(frozen=True)
class CheckinWindow:
    """Cửa sổ làm thủ tục: mở trước giờ bay `opens_before`, đóng trước giờ bay `closes_before`.

    NV01 thống nhất mở trước 180 phút, đóng trước 30 phút; bao gồm cả hai biên.
    Hợp đồng quy định khoảng thời gian theo kịch bản demo, không ấn định số phút.
    """

    opens_before: timedelta = timedelta(minutes=180)
    closes_before: timedelta = timedelta(minutes=30)


def _aware(dt: datetime) -> datetime:
    """Datetime không có múi giờ được coi là giờ Việt Nam."""
    return dt if dt.utcoffset() is not None else dt.replace(tzinfo=VN_TZ)


def is_within_checkin_window(
    departure_time: datetime, now: datetime, window: CheckinWindow
) -> bool:
    if not isinstance(departure_time, datetime) or not isinstance(now, datetime):
        return False
    try:
        if not timedelta(0) <= window.closes_before <= window.opens_before:
            return False
        departure = _aware(departure_time)
        current = _aware(now)
        return departure - window.opens_before <= current <= departure - window.closes_before
    except (TypeError, ValueError, OverflowError):
        # Dữ liệu thời gian bất thường không được qua luật hoặc gây lỗi 500.
        return False


def validate_ticket(
    booking_status: str,
    departure_time: datetime,
    now: datetime,
    window: CheckinWindow,
    flight_status: str | None = None,
) -> FailCode | None:
    """None nếu vé hợp lệ, ngược lại trả FailCode lý do.

    Thứ tự: trạng thái vé -> trạng thái chuyến bay -> thời gian làm thủ tục.
    Chỉ ON_TIME, DELAYED, BOARDING được kiểm tra thời gian; thiếu/lạ bị từ chối.
    """
    if (
        not isinstance(booking_status, str)
        or booking_status.strip().upper() not in VALID_BOOKING_STATUSES
    ):
        return FailCode.TICKET_INVALID_STATUS
    if (
        not isinstance(flight_status, str)
        or flight_status.strip().upper() not in VALID_FLIGHT_STATUSES
    ):
        return FailCode.TICKET_INVALID_STATUS
    if not is_within_checkin_window(departure_time, now, window):
        return FailCode.TICKET_TIME_INVALID
    return None
