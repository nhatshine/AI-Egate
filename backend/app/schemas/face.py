"""Phản hồi bước so khuôn mặt (bước cuối)."""
from pydantic import BaseModel

from app.core.enums import SessionStatus
from app.schemas.session import SessionResult


class FaceStepResponse(BaseModel):
    session_id: str
    status: SessionStatus
    result: SessionResult  # PASS hoặc FAIL; phiên luôn kết thúc (DONE)