"""Gắn X-Request-ID cho mọi phản hồi để truy vết lỗi mà không cần ghi dữ liệu người dùng."""
import logging
from uuid import uuid4

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from app.core.logging import request_id_var


class RequestIdMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        request_id = uuid4().hex
        request.scope["server_request_id"] = request_id
        token = request_id_var.set(request_id)
        try:
            response = await call_next(request)
        except Exception:
            # Preserve correlation before ServerErrorMiddleware/Uvicorn unwind context.
            logging.getLogger("app.errors").exception("technical_error")
            raise
        finally:
            request_id_var.reset(token)
        response.headers["X-Request-ID"] = request_id
        return response
