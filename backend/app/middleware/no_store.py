"""Middleware tắt cache phản hồi (Điều 14: giảm dữ liệu lưu trữ)."""

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response


class NoStoreMiddleware(BaseHTTPMiddleware):
    """Gắn Cache-Control: no-store cho mọi phản hồi, kể cả lỗi."""

    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"
        return response