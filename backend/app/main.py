import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI

from app.api.v1.router import api_router
from app.core.config import ensure_safe_secrets, get_settings
from app.core.errors import register_error_handlers
from app.core.logging import configure_logging
from app.middleware.access_log import SecureAccessLogMiddleware
from app.middleware.body_limit import BodyLimitMiddleware
from app.middleware.cors import add_cors
from app.middleware.no_store import NoStoreMiddleware
from app.middleware.rate_limit import AdminRateLimitMiddleware
from app.middleware.request_id import RequestIdMiddleware
from app.services.session import run_session_cleanup
from app.services.vision_client import close_vision_client, get_vision_client


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    cleanup: asyncio.Task[None] | None = None
    try:
        try:
            # Fail startup if real AI cannot warm up; still release partial resources.
            if get_settings().vision_mode == "real":
                get_vision_client().warmup()
            cleanup = asyncio.create_task(
                run_session_cleanup(get_settings().session_cleanup_interval_seconds)
            )
            yield
        finally:
            try:
                if cleanup is not None:
                    cleanup.cancel()
                    with suppress(asyncio.CancelledError):
                        await cleanup
            finally:
                close_vision_client()
    except Exception:
        # Uvicorn lifespan logs a preformatted traceback; emit safe diagnostics first.
        logging.getLogger("app.lifecycle").exception("technical_error")
        raise


def create_app() -> FastAPI:
    configure_logging()
    # Ngoài môi trường dev mà còn bí mật mặc định thì từ chối khởi động.
    ensure_safe_secrets(get_settings())
    app = FastAPI(title="AI eGate Kiosk API", version="0.1.0", lifespan=lifespan)
    # Thêm trước = nằm trong; thêm sau = bọc ngoài. Từ trong ra ngoài:
    # rate limit -> CORS -> no-store -> request id.
    app.add_middleware(AdminRateLimitMiddleware)
    app.add_middleware(BodyLimitMiddleware)
    add_cors(app)
    app.add_middleware(NoStoreMiddleware)
    app.add_middleware(RequestIdMiddleware)
    app.add_middleware(SecureAccessLogMiddleware)
    register_error_handlers(app)
    app.include_router(api_router)
    return app


app = create_app()
# Chạy: python -m app.serve     Swagger: http://localhost:8000/docs
