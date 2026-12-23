"""Phản hồi bước liveness."""
from pydantic import BaseModel

from app.core.enums import SessionStatus
from app.schemas.session import SessionResult


class LivenessStepResponse(BaseModel):
    session_id: str
    status: SessionStatus
    result: SessionResult | None = None  # có khi FAIL (LIVENESS_FAIL), phiên đã kết thúc