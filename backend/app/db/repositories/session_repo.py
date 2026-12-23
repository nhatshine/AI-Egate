"""Nhật ký kết quả xác thực (bảng verification_sessions): giao diện và bản trong RAM.

Phiên đang chạy vẫn nằm trong services/session.py (RAM, có TTL). Chỉ khi có kết
quả cuối mới ghi một dòng vào đây."""
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True)
class SessionLogEntry:
    """Chỉ lưu kết quả. KHÔNG lưu ảnh, KHÔNG lưu số định danh thô."""

    session_id: str
    result: str
    created_at: datetime
    ticket_id: str | None = None
    id_number_masked: str | None = None
    fail_reason: str | None = None
    latency: dict[str, float] = field(default_factory=dict)  # 7 trường *_ms


class SessionLogRepository(Protocol):
    def add(self, entry: SessionLogEntry) -> None: ...

    def list_recent(self, limit: int = 50) -> list[SessionLogEntry]:
        """Mới nhất trước."""
        ...

    def clear(self) -> int:
        """Xóa toàn bộ nhật ký, trả số dòng đã xóa (wipe_service dùng)."""
        ...

class InMemorySessionLogRepository:
    def __init__(self) -> None:
        self._entries: list[SessionLogEntry] = []

    def add(self, entry: SessionLogEntry) -> None:
        self._entries.append(entry)

    def list_recent(self, limit: int = 50) -> list[SessionLogEntry]:
        return list(reversed(self._entries))[:limit]

    def clear(self) -> int:
        """Dùng cho wipe_service (xóa dữ liệu sau demo). Trả số dòng đã xóa."""
        count = len(self._entries)
        self._entries.clear()
        return count