"""Endpoint dành cho admin (Điều 14.2: chỉ admin xem log kỹ thuật và xóa dữ liệu demo).

Cả router yêu cầu header X-Admin-Token. Dependency này chạy trước mọi dependency
khác nên người không có token không chạm được vào service.
"""
from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_verification_service, require_admin
from app.schemas.admin import (
    FieldStatsOut,
    MetricsOut,
    SessionLogItem,
    SessionLogList,
    WipeResponse,
)
from app.services.metrics_service import compute_metrics
from app.services.verification_service import VerificationService
from app.services.wipe_service import wipe_demo_data

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_admin)])

ServiceDep = Annotated[VerificationService, Depends(get_verification_service)]


@router.get("/sessions", response_model=SessionLogList)
def list_sessions(
    service: ServiceDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> SessionLogList:
    """Nhật ký kết quả gần nhất (mới trước). Số định danh đã che sẵn."""
    entries = service.logs.list_recent(limit)
    return SessionLogList(items=[SessionLogItem(**asdict(e)) for e in entries])


@router.post("/wipe", response_model=WipeResponse)
def wipe(service: ServiceDep) -> WipeResponse:
    """Xóa mọi phiên và nhật ký sau demo. Gọi lại nhiều lần vẫn an toàn."""
    report = wipe_demo_data(service.logs)
    return WipeResponse(
        sessions_cleared=report.sessions_cleared,
        log_entries_cleared=report.log_entries_cleared,
    )


@router.get("/metrics", response_model=MetricsOut)
def metrics(service: ServiceDep) -> MetricsOut:
    """Median/P95 từng trường latency và số PASS/FAIL, tính trên toàn bộ nhật ký."""
    m = compute_metrics(service.logs.list_recent(100_000))
    return MetricsOut(
        total_sessions=m.total_sessions,
        pass_count=m.pass_count,
        fail_count=m.fail_count,
        latency={k: FieldStatsOut(**asdict(v)) for k, v in m.latency.items()},
    )