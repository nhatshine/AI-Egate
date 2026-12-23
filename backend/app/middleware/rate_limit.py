"""Giới hạn tốc độ cho /api/v1/admin/* (chống dò ADMIN_TOKEN, Điều 14.2).

CỐ Ý không áp cho các endpoint kiosk: frontend gửi khung hình liên tục nên
không được bị chặn.
"""
import math
import time
from collections import deque
from collections.abc import Callable
from functools import lru_cache

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.core.config import get_settings

ADMIN_PREFIX = "/api/v1/admin"
WINDOW_SECONDS = 60


class SlidingWindowLimiter:
    """Cửa sổ trượt: tối đa `limit` lượt trong `window_seconds` giây cho mỗi khóa."""

    def __init__(
        self,
        limit: int,
        window_seconds: float = WINDOW_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.limit = limit
        self._window = window_seconds
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}

    def check(self, key: str) -> int:
        """Trả 0 nếu được phép (và ghi nhận lượt này); ngược lại trả số giây phải chờ."""
        now = self._clock()
        hits = self._hits.setdefault(key, deque())
        cutoff = now - self._window
        while hits and hits[0] <= cutoff:
            hits.popleft()
        if len(hits) >= self.limit:
            return max(1, math.ceil(hits[0] + self._window - now))
        hits.append(now)
        return 0

    def reset(self) -> None:
        self._hits.clear()


@lru_cache
def get_admin_limiter() -> SlidingWindowLimiter:
    return SlidingWindowLimiter(get_settings().admin_rate_limit_per_minute)


class AdminRateLimitMiddleware(BaseHTTPMiddleware):
    def __init__(
        self,
        app,
        limiter: SlidingWindowLimiter | None = None,
        prefix: str = ADMIN_PREFIX,
    ) -> None:
        super().__init__(app)
        self._limiter = limiter
        self._prefix = prefix

    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        if not request.url.path.startswith(self._prefix):
            return await call_next(request)
        limiter = self._limiter or get_admin_limiter()
        # Dùng IP kết nối trực tiếp; không tin X-Forwarded-For (client tự giả được).
        key = request.client.host if request.client else "unknown"
        wait = limiter.check(key)
        if wait:
            return JSONResponse(
                status_code=429,
                content={"detail": "Too Many Requests"},
                headers={"Retry-After": str(wait)},
            )
        return await call_next(request)