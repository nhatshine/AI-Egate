"""Truy cập dữ liệu vé: giao diện (Protocol) và bản trong RAM để dev/test.

Bản PostgreSQL sẽ thêm sau khi Thành chốt schema, giữ nguyên tên hàm nên
phần còn lại của backend không phải sửa."""
from collections.abc import Iterable
from typing import Protocol

from app.services.rule_engine import TicketInfo


class TicketRepository(Protocol):
    def get_by_id(self, ticket_id: str) -> TicketInfo | None:
        """Trả vé (đã gộp giờ bay của chuyến) hoặc None nếu không có."""
        ...


class InMemoryTicketRepository:
    def __init__(self, tickets: Iterable[TicketInfo] = ()) -> None:
        self._by_id = {t.ticket_id: t for t in tickets}

    def get_by_id(self, ticket_id: str) -> TicketInfo | None:
        return self._by_id.get(ticket_id)