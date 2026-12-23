"""Xóa dữ liệu demo (Điều 14.4): phiên trong RAM và nhật ký kết quả."""
from dataclasses import dataclass

from app.db.repositories.session_repo import SessionLogRepository
from app.services import session as session_service


@dataclass(frozen=True)
class WipeReport:
    """Số lượng đã xóa, dùng làm bằng chứng cho Biên bản xác nhận xóa dữ liệu."""

    sessions_cleared: int
    log_entries_cleared: int


def wipe_demo_data(logs: SessionLogRepository) -> WipeReport:
    """Xóa mọi phiên đang chạy và toàn bộ nhật ký. Chạy lại nhiều lần vẫn an toàn."""
    with session_service.wipe_guard():
        return WipeReport(
            sessions_cleared=session_service.clear_all_sessions(),
            log_entries_cleared=logs.clear(),
        )
