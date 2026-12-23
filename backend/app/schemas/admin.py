"""Schema cho endpoint admin. Không có trường nào chứa số định danh thô hay ảnh."""
from datetime import datetime

from pydantic import BaseModel, Field


class SessionLogItem(BaseModel):
    session_id: str
    result: str
    created_at: datetime
    ticket_id: str | None = None
    id_number_masked: str | None = None  # dạng ****1234
    fail_reason: str | None = None
    latency: dict[str, float] = Field(default_factory=dict)


class SessionLogList(BaseModel):
    items: list[SessionLogItem]


class WipeResponse(BaseModel):
    """Chỉ có số đếm, làm bằng chứng cho Biên bản xác nhận xóa dữ liệu (14.4)."""

    sessions_cleared: int
    log_entries_cleared: int


class FieldStatsOut(BaseModel):
    count: int
    median_ms: float | None = None
    p95_ms: float | None = None


class MetricsOut(BaseModel):
    total_sessions: int
    pass_count: int
    fail_count: int
    latency: dict[str, FieldStatsOut]