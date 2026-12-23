"""Allowlisted console output. Never interpolate application payloads or tracebacks."""
import json
import logging
import logging.config
import math
import re
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path

from starlette.routing import BaseRoute
from uvicorn.logging import AccessFormatter

from app.core.enums import ErrorCode

# request_id của yêu cầu đang xử lý; "-" khi ngoài yêu cầu HTTP.
request_id_var: ContextVar[str] = ContextVar("request_id", default="-")

# CMND (9 số) và CCCD (12 số). Không đụng mã vé (TK000001: chỉ 6 số) hay số ms.
_LONG_NUMBER = re.compile(r"(?<!\d)(\d{9,12})(?!\d)")

_configured = False
_original_get_message = logging.LogRecord.getMessage

_APP = Path(__file__).resolve().parents[1]
_LOCATIONS = {str(p.resolve()): p.relative_to(_APP).as_posix() for p in _APP.rglob("*.py")}
_ERROR_TYPES = frozenset({
    "Exception", "RuntimeError", "ValueError", "TypeError", "OSError", "TimeoutError",
    "ConnectionError", "AppError", "OperationalError", "IntegrityError", "DatabaseError",
    "CancelledError", "ExceptionGroup", "RequestValidationError",
    "FileNotFoundError", "ImportError", "ModuleNotFoundError",
})
_EVENTS = {
    "Exception in ASGI application\n": "asgi_error",
    "Started server process [%d]": "server_started",
    "Finished server process [%d]": "server_stopped",
    "Waiting for application startup.": "startup_waiting",
    "Application startup complete.": "startup_complete",
    "Application startup failed. Exiting.": "startup_failed",
    "Waiting for application shutdown.": "shutdown_waiting",
    "Application shutdown complete.": "shutdown_complete",
    "Application shutdown failed. Exiting.": "shutdown_failed",
    "Shutting down": "shutdown_started",
    "technical_error": "technical_error",
}
_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "TRACE"})


def _location(filename: str, lineno: int) -> str | None:
    relative = _LOCATIONS.get(str(Path(filename).resolve()))
    return f"app/{relative}:{lineno}" if relative else None


class SafeFormatter(logging.Formatter):
    """Ignore msg/args/extra, exception text, cause, locals and cached exc_text.

    Only static events, server-owned correlation and code locations are emitted.
    Raw records remain compatible with Uvicorn; adding another sink requires this formatter.
    """

    def format(self, record: logging.LogRecord) -> str:
        try:
            event = _EVENTS.get(record.msg, "application_log") if type(record.msg) is str else (
                "application_log"
            )
            request_id = getattr(record, "_server_request_id", "-")
            if type(request_id) is not str or not re.fullmatch(r"[a-f0-9]{32}", request_id):
                request_id = "-"
            data = {
                "level": logging.getLevelName(record.levelno)
                if record.levelno in (10, 20, 30, 40, 50) else "UNKNOWN",
                "event": event, "request_id": request_id,
            }
            location = _location(record.pathname, record.lineno)
            if record.exc_info and record.exc_info[1] is not None:
                exc = record.exc_info[1]
                name = type(exc).__name__
                data["error_type"] = name if name in _ERROR_TYPES else "Exception"
                code = getattr(exc, "code", None)
                if isinstance(code, ErrorCode):
                    data["error_code"] = code.value
                tb = record.exc_info[2]
                while tb is not None:
                    location = _location(tb.tb_frame.f_code.co_filename, tb.tb_lineno) or location
                    tb = tb.tb_next
            if location:
                data["location"] = location
            return json.dumps(data, ensure_ascii=True)
        except Exception:  # noqa: BLE001 - formatter failures must never print the raw record
            # Do not let logging.handleError print the original record to stderr.
            return '{"level":"ERROR","event":"logging_format_error"}'


@dataclass(frozen=True)
class AccessEvent:
    method: str
    route: BaseRoute | None
    status: int
    duration_ms: float


class SafeAccessFormatter(AccessFormatter):
    """Compatible with Uvicorn's constructor, bypass its raw request_line builder."""

    def format(self, record: logging.LogRecord) -> str:
        try:
            return self._format_access(record)
        except Exception:  # noqa: BLE001 - logging.handleError exposes raw msg/args otherwise
            return ('{"method":"OTHER","route_template":"UNMATCHED",'
                    '"status":500,"duration_ms":null}')

    def _format_access(self, record: logging.LogRecord) -> str:
        event = getattr(record, "access_event", None)
        method, route, status, duration = "OTHER", "UNMATCHED", 500, None
        if type(event) is AccessEvent:
            method, route, status, duration = (
                event.method, getattr(event.route, "path", "UNMATCHED")
                if isinstance(event.route, BaseRoute) else "UNMATCHED",
                event.status, event.duration_ms
            )
        elif type(record.args) is tuple and len(record.args) == 5:
            # Safe fallback for native Uvicorn records; full_path is never inspected.
            method, status = record.args[1], record.args[4]
        return json.dumps({
            "method": method if type(method) is str and method in _METHODS else "OTHER",
            "route_template": route if type(route) is str else "UNMATCHED",
            "status": status if type(status) is int and 100 <= status <= 599 else 500,
            "duration_ms": duration if type(duration) in (int, float)
            and math.isfinite(duration) and duration >= 0 else None,
        }, ensure_ascii=True, allow_nan=False)


LOGGING_CONFIG = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "safe": {"()": SafeFormatter},
        "access": {"()": SafeAccessFormatter},
    },
    "handlers": {
        "safe": {"class": "logging.StreamHandler", "formatter": "safe", "stream": "ext://sys.stderr"},
        "access": {"class": "logging.StreamHandler", "formatter": "access", "stream": "ext://sys.stdout"},
    },
    "root": {"handlers": ["safe"], "level": "INFO"},
    "loggers": {
        "uvicorn": {"handlers": ["safe"], "level": "INFO", "propagate": False},
        "uvicorn.error": {"handlers": ["safe"], "level": "INFO", "propagate": False},
        # Replaced by app.access so raw URLs never reach a console handler.
        "uvicorn.access": {"handlers": [], "level": "INFO", "propagate": False},
        "app.access": {"handlers": ["access"], "level": "INFO", "propagate": False},
    },
}


def redact(text: str) -> str:
    """Che dãy 9-12 chữ số, chỉ giữ 4 số cuối (dạng ****1234)."""
    return _LONG_NUMBER.sub(lambda m: "****" + m.group(1)[-4:], text)


def configure_logging() -> None:
    """Install secure sinks; legacy numeric masking is only defense in depth."""
    global _configured
    if _configured:
        return
    previous = logging.getLogRecordFactory()

    def get_message(self: logging.LogRecord) -> str:
        return redact(_original_get_message(self))

    def factory(*args, **kwargs) -> logging.LogRecord:
        record = previous(*args, **kwargs)
        record.request_id = request_id_var.get()
        record._server_request_id = request_id_var.get()
        return record

    logging.LogRecord.getMessage = get_message
    logging.setLogRecordFactory(factory)
    logging.config.dictConfig(LOGGING_CONFIG)
    # Existing third-party handlers must not retain an unsafe formatter.
    for logger in logging.Logger.manager.loggerDict.values():
        if isinstance(logger, logging.Logger) and logger.name != "app.access":
            for handler in logger.handlers:
                handler.setFormatter(SafeFormatter())
    if logging.lastResort is not None:
        logging.lastResort.setFormatter(SafeFormatter())
    _configured = True
