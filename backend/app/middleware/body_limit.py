"""Từ chối request có Content-Length quá lớn trước khi đọc body (chống cạn RAM/đĩa)."""
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

# 150 khung * 5 MB là trần lý thuyết; thực tế tổng bị giới hạn 30 MB, cộng dư cho phần multipart.
MAX_BODY_BYTES = 32 * 1024 * 1024


class BodyLimitMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        length = request.headers.get("content-length")
        if length is not None and (not length.isdigit() or int(length) > MAX_BODY_BYTES):
            return JSONResponse(
                status_code=413,
                content={"error": {"code": "INVALID_REQUEST", "message": "Dữ liệu gửi lên quá lớn"}},
            )
        return await call_next(request)