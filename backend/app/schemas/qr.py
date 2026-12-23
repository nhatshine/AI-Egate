"""Hình dạng dữ liệu của bước quét QR định danh."""
from pydantic import BaseModel

from app.core.enums import SessionStatus
from app.schemas.session import SessionResult


class IdentityStepResponse(BaseModel):
    session_id: str
    status: SessionStatus
    result: SessionResult | None = None  # có khi FAIL (phiên đã kết thúc)