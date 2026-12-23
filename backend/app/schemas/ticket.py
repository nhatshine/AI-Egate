"""Hình dạng dữ liệu của bước nhập/quét vé."""
from datetime import datetime

from pydantic import BaseModel

from app.core.enums import SessionStatus
from app.schemas.session import SessionResult


class TicketPreview(BaseModel):
    """Thông tin vé trả về kiosk. Cố ý KHÔNG có hash hay số định danh."""

    ticket_id: str
    departure_time: datetime


class TicketStepResponse(BaseModel):
    session_id: str
    status: SessionStatus
    ticket: TicketPreview | None = None
    result: SessionResult | None = None  # có khi FAIL (phiên đã kết thúc)