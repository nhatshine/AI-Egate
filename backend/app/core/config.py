"""Cấu hình đọc từ biến môi trường / file .env (không hard-code bí mật vào code)."""
from datetime import datetime, timedelta
from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Giá trị mặc định/mẫu: KHÔNG được dùng khi chạy ngoài môi trường dev.
_INSECURE_SECRETS = {"", "dev-only-change-me", "dev-admin-token", "doi-gia-tri-nay"}
_MIN_SECRET_LENGTH = 16


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "dev"
    database_url: str = "postgresql+psycopg://kiosk:kiosk@localhost:5432/kiosk"
    hmac_pepper: str = "dev-only-change-me"   # dùng để hash CCCD (ADR 0002)
    admin_token: str = "dev-admin-token"      # tạm; sẽ làm xác thực admin sau
    session_ttl_seconds: int = 120            # phiên hết hạn sau 2 phút
    session_cleanup_interval_seconds: float = Field(default=1.0, gt=0, allow_inf_nan=False)
    cors_origins: list[str] = ["http://localhost:5173"]  # địa chỉ frontend (Vite)
    # Giới hạn kỹ thuật để chuyển sang timedelta an toàn; cửa sổ đảo bị Rule Engine từ chối.
    checkin_opens_hours_before: float = Field(
        default=3, ge=0, le=timedelta.max.days * 24, allow_inf_nan=False
    )
    checkin_closes_minutes_before: int = Field(
        default=30, ge=0, le=timedelta.max.days * 24 * 60
    )
    demo_now: datetime | None = None
    admin_rate_limit_per_minute: int = 30     # số lượt/phút/IP vào /api/v1/admin (chống dò token)
    vision_mode: Literal["stub", "real"] = "stub"  # stub: AI giả (chỉ dev); real: kiosk_ai thật
    thresholds_path: str | None = None             # mặc định ai/kiosk_ai/thresholds.json
    use_db: bool = False                           # true: dùng PostgreSQL (DATABASE_URL); false: dữ liệu giả trong RAM (chỉ dev)
    
    def insecure_secret_names(self) -> list[str]:
        """Tên các bí mật còn là giá trị mặc định hoặc quá ngắn."""
        bad = []
        if self.hmac_pepper in _INSECURE_SECRETS or len(self.hmac_pepper) < _MIN_SECRET_LENGTH:
            bad.append("HMAC_PEPPER")
        if self.admin_token in _INSECURE_SECRETS or len(self.admin_token) < _MIN_SECRET_LENGTH:
            bad.append("ADMIN_TOKEN")
        return bad


def ensure_safe_secrets(settings: Settings) -> None:
    """Ngoài môi trường dev, từ chối khởi động nếu còn bí mật mặc định."""
    if settings.app_env == "dev":
        return
    bad = settings.insecure_secret_names()
    if bad:
        raise RuntimeError(
            "Cấu hình không an toàn: hãy đặt giá trị riêng (từ 16 ký tự) cho "
            + ", ".join(bad)
            + " trong biến môi trường, không dùng giá trị mặc định."
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
