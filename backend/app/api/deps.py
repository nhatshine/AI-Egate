"""Các dependency dùng chung cho router (kiểm tra môi trường, cấp service...)."""
import hmac
from collections.abc import Callable
from typing import Any

from fastapi import Header, HTTPException

from app.core.config import get_settings
from app.core.enums import ErrorCode
from app.core.errors import AppError
from app.db.repositories.demo_data import build_demo_data
from app.db.repositories.identity_repo import InMemoryIdentityRepository
from app.db.repositories.pg_repos import (
    PgIdentityRepository,
    PgSessionLogRepository,
    PgTicketRepository,
)
from app.db.repositories.session_repo import InMemorySessionLogRepository
from app.db.repositories.ticket_repo import InMemoryTicketRepository
from app.services.embedding_store import load_embedding
from app.services.verification_service import VerificationService
from app.services.vision_client import VisionClient, get_vision_client

_service: VerificationService | None = None


def require_dev_mode() -> None:
    """Chặn endpoint MOCK khi không chạy ở môi trường dev.

    Endpoint mock trả PASS mà không xác thực gì, nên ngoài dev phải trả 404
    như thể nó không tồn tại.
    """
    if get_settings().app_env != "dev":
        raise HTTPException(status_code=404, detail="Not Found")


def require_admin(x_admin_token: str | None = Header(default=None)) -> None:
    """Chỉ cho qua khi header X-Admin-Token khớp ADMIN_TOKEN (Điều 14.2: phân quyền).

    So sánh thời gian không đổi; không ghi token vào log hay thông báo lỗi.
    """
    if not x_admin_token:
        raise HTTPException(status_code=401, detail="Unauthorized")
    expected = get_settings().admin_token.encode("utf-8")
    given = x_admin_token.encode("utf-8")
    if not hmac.compare_digest(given, expected):
        raise HTTPException(status_code=401, detail="Unauthorized")


def get_verification_service() -> VerificationService:
    """Cấp VerificationService.

    USE_DB=true: dữ liệu thật trong PostgreSQL, chạy được ở mọi môi trường.
    Ngược lại: dữ liệu giả trong RAM, chỉ APP_ENV=dev (kiểm tra MỖI lần gọi).
    """
    global _service
    settings = get_settings()
    if not settings.use_db and settings.app_env != "dev":
        raise AppError(
            ErrorCode.INTERNAL_ERROR, "Nguồn dữ liệu thật chưa được cấu hình (USE_DB)", 503
        )
    if _service is not None:
        return _service
    if settings.use_db:
        url = settings.database_url
        _service = VerificationService(
            PgTicketRepository(url),
            PgIdentityRepository(url),
            PgSessionLogRepository(url),
            settings,
        )
    else:
        tickets, identities = build_demo_data(settings.hmac_pepper)
        _service = VerificationService(
            InMemoryTicketRepository(tickets),
            InMemoryIdentityRepository(identities),
            InMemorySessionLogRepository(),
            settings,
        )
    return _service


def get_vision() -> VisionClient:
    """Cấp VisionClient (stub ở dev, real khi VISION_MODE=real)."""
    return get_vision_client()


def get_embedding_loader() -> Callable[[str | None], Any]:
    """Real: nạp .npy thật. Stub (chỉ dev): AI giả không đọc embedding nên trả None."""
    if get_settings().vision_mode == "real":
        return load_embedding
    return lambda face_ref: None