"""Access metadata only, including failures before a response starts."""
import logging
from time import perf_counter

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.logging import AccessEvent


class SecureAccessLogMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = perf_counter()
        status = 500

        async def capture(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, capture)
        finally:
            # Router-owned template, never scope.path/raw_path/query_string or headers.
            route = scope.get("route")
            event = AccessEvent(scope.get("method", "OTHER"), route, status,
                                round((perf_counter() - started) * 1000, 3))
            logging.getLogger("app.access").info("http_request", extra={"access_event": event})
