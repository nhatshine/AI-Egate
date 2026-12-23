"""Synthetic payloads only; exercise the actual formatter boundary."""
import asyncio
import io
import json
import logging
import sys
from types import SimpleNamespace
from uuid import UUID

import pytest
from app.core import logging as secure
from app.core.enums import ErrorCode
from app.core.errors import AppError, register_error_handlers
from app.middleware.access_log import SecureAccessLogMiddleware
from app.middleware.request_id import RequestIdMiddleware
from fastapi import FastAPI
from fastapi.testclient import TestClient
from uvicorn.logging import AccessFormatter

MARKER = "SYNTHETIC_SECRET_MARKER"


def test_actual_access_formatter_drops_raw_url_and_query() -> None:
    formatter_type = getattr(secure, "SafeAccessFormatter", AccessFormatter)
    formatter = formatter_type('%(request_line)s %(status_code)s')
    record = logging.LogRecord(
        "uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1", "GET", f"/unknown/{MARKER}?token=%53{MARKER}", "1.1", 404), None,
    )
    assert MARKER not in formatter.format(record)


@pytest.mark.parametrize("payload", [
    f"CCCD|MI01|012-345-678-901|{MARKER}|2099-01-01|M",
    f"Bearer {MARKER}", f"data:image/jpeg;base64,{MARKER}",
])
def test_application_formatter_drops_message_args_and_extra(payload: str) -> None:
    formatter_type = getattr(secure, "SafeFormatter", logging.Formatter)
    record = logging.LogRecord("app.test", logging.ERROR, __file__, 1, "%s", (payload,), None)
    record.payload = payload
    record.request_id = payload
    output = formatter_type().format(record)
    assert MARKER not in output
    assert "012-345-678-901" not in output
    assert "2099-01-01" not in output
    assert "CCCD" not in output
    assert "base64" not in output


@pytest.fixture
def console():
    """Capture production formatters, not caplog's independent formatter."""
    stream = io.StringIO()
    loggers = [logging.getLogger(), logging.getLogger("app.access"),
               logging.getLogger("uvicorn.error")]
    handlers = []
    for logger in loggers:
        handler = logging.StreamHandler(stream)
        handler.setFormatter(secure.SafeAccessFormatter() if logger.name == "app.access"
                             else secure.SafeFormatter())
        logger.addHandler(handler)
        handlers.append((logger, handler))
    yield stream
    for logger, handler in handlers:
        logger.removeHandler(handler)
        handler.close()


def _http_app() -> FastAPI:
    app = FastAPI()
    register_error_handlers(app)
    app.add_middleware(RequestIdMiddleware)
    app.add_middleware(SecureAccessLogMiddleware)

    @app.get("/known/{item}")
    def known(item: str):
        logging.getLogger("app.synthetic").warning("%s", MARKER,
                                                  extra={"body": MARKER})
        return {"ok": True}

    @app.get("/validate")
    def validate(count: int):
        return {"count": count}

    @app.get("/boom")
    def boom():
        try:
            raise ValueError(MARKER)
        except ValueError as exc:
            raise RuntimeError(MARKER) from exc

    return app


@pytest.mark.parametrize("url,route,status", [
    (f"/known/{MARKER}?token={MARKER}", "/known/{item}", 200),
    (f"/unknown/%53{MARKER}?token={MARKER}", "UNMATCHED", 404),
    (f"/validate?count={MARKER}", "/validate", 422),
    ("/boom", "/boom", 500),
])
def test_http_console_allowlist_and_backend_request_id(console, url, route, status):
    client = TestClient(_http_app(), raise_server_exceptions=False)
    response = client.get(url, headers={"X-Request-ID": MARKER})
    assert response.status_code == status
    assert UUID(response.headers["x-request-id"]).version == 4
    rows = [json.loads(line) for line in console.getvalue().splitlines()]
    access = [row for row in rows if "route_template" in row]
    assert len(access) == 1
    assert set(access[0]) == {"method", "route_template", "status", "duration_ms"}
    assert access[0]["route_template"] == route
    assert access[0]["method"] == "GET" and access[0]["status"] == status
    assert access[0]["duration_ms"] >= 0
    assert MARKER not in console.getvalue()
    assert MARKER not in response.text
    if status == 200:
        app_row = next(row for row in rows if row.get("event") == "application_log")
        assert app_row["request_id"] == response.headers["x-request-id"]
    if status == 500:
        error = next(row for row in rows if row.get("event") == "technical_error")
        assert error["request_id"] == response.headers["x-request-id"]
        assert error["error_type"] == "RuntimeError"


@pytest.mark.parametrize("failure", ["startup", "shutdown"])
@pytest.mark.parametrize("through_uvicorn", [False, True])
def test_lifespan_errors_keep_safe_diagnostics(console, monkeypatch, failure, through_uvicorn):
    from app.main import lifespan

    def fail():
        raise RuntimeError(MARKER)

    monkeypatch.setattr("app.main.get_settings", lambda: SimpleNamespace(
        vision_mode="real", session_cleanup_interval_seconds=1))
    monkeypatch.setattr("app.main.get_vision_client", lambda: SimpleNamespace(
        warmup=fail if failure == "startup" else lambda: None))
    monkeypatch.setattr("app.main.close_vision_client", fail if failure == "shutdown" else lambda: None)

    async def run():
        if through_uvicorn:
            from uvicorn import Config
            from uvicorn.lifespan.on import LifespanOn

            manager = LifespanOn(Config(FastAPI(lifespan=lifespan), log_config=None, lifespan="on"))
            await manager.startup()
            if failure == "shutdown":
                assert not manager.should_exit
                await manager.shutdown()
            assert manager.should_exit
            return
        with pytest.raises(RuntimeError, match=MARKER):
            async with lifespan(FastAPI()):
                pass

    asyncio.run(run())
    out = console.getvalue()
    assert MARKER not in out
    row = next(json.loads(line) for line in out.splitlines()
               if json.loads(line).get("event") == "technical_error")
    assert row["error_type"] == "RuntimeError"
    assert row["location"].startswith("app/main.py:")
    if through_uvicorn:
        assert any(json.loads(line).get("event") == "startup_waiting" for line in out.splitlines())


def test_real_uvicorn_asgi_exception_boundary(console):
    """Run Uvicorn's real error boundary without a socket or subprocess."""
    from uvicorn.protocols.http.h11_impl import RequestResponseCycle

    async def run():
        messages = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            messages.append(message)
            if message["type"] == "http.response.start":
                cycle.response_started = True

        cycle = SimpleNamespace(
            scope={"type": "http", "method": "GET", "path": "/boom", "raw_path": b"/boom",
                   "query_string": b"", "headers": [], "http_version": "1.1",
                   "scheme": "http", "server": ("localhost", 8000),
                   "client": ("localhost", 1)},
            receive=receive, send=send, logger=logging.getLogger("uvicorn.error"),
            response_started=False, transport=SimpleNamespace(close=lambda: None),
        )
        await RequestResponseCycle.run_asgi(cycle, _http_app())
        assert next(m for m in messages if m["type"] == "http.response.start")["status"] == 500

    asyncio.run(run())
    rows = [json.loads(line) for line in console.getvalue().splitlines()]
    error = next(row for row in rows if row.get("event") == "asgi_error")
    assert error["error_type"] == "RuntimeError"
    assert MARKER not in console.getvalue()


def test_error_type_code_and_code_location_survive_without_payload():
    try:
        # A real Backend code location, no database connection.
        from app.services import session
        session.get_session(MARKER)
    except AppError:
        record = logging.LogRecord("app.errors", logging.ERROR, __file__, 1,
                                   MARKER, (MARKER,), sys.exc_info())
    record.exc_text = MARKER
    record.secret = MARKER
    out = json.loads(secure.SafeFormatter().format(record))
    assert out["error_type"] == "AppError"
    assert out["error_code"] == ErrorCode.SESSION_NOT_FOUND.value
    assert out["location"].startswith("app/services/session.py:")
    assert MARKER not in json.dumps(out)


def test_bad_record_cannot_trigger_logging_handle_error():
    record = logging.LogRecord("app.test", logging.ERROR, __file__, 1, MARKER, (), None)
    record.pathname = object()
    assert json.loads(secure.SafeFormatter().format(record))["event"] == "logging_format_error"
    record.access_event = secure.AccessEvent("GET", "/safe", 200, float("nan"))
    out = secure.SafeAccessFormatter().format(record)
    assert MARKER not in out
    assert json.loads(out)["route_template"] == "UNMATCHED"
    record.access_event = secure.AccessEvent(MARKER, MARKER, MARKER, MARKER)
    out = json.loads(secure.SafeAccessFormatter().format(record))
    assert out == {"method": "OTHER", "route_template": "UNMATCHED",
                   "status": 500, "duration_ms": None}


@pytest.mark.parametrize("failure,expected", [("db", 503), ("vision", 422), ("unexpected", 500)])
def test_real_error_wrappers_with_fake_db_and_vision(console, monkeypatch, failure, expected):
    from datetime import datetime, timedelta

    import psycopg
    from app.api.deps import get_verification_service, get_vision
    from app.core.config import Settings
    from app.core.security import hash_id_number
    from app.db import pg
    from app.db.repositories.identity_repo import InMemoryIdentityRepository
    from app.db.repositories.pg_repos import PgTicketRepository
    from app.db.repositories.session_repo import InMemorySessionLogRepository
    from app.db.repositories.ticket_repo import InMemoryTicketRepository
    from app.main import create_app
    from app.services.rule_engine import TicketInfo
    from app.services.verification_service import VerificationService
    from app.services.vision_client import RealVisionClient

    settings = Settings(_env_file=None, use_db=False, app_env="dev", vision_mode="stub",
                        hmac_pepper="synthetic-pepper", demo_now=datetime(2026, 11, 20, 7))
    ticket = TicketInfo("SYNTHETIC_TICKET", "SYNTHETIC PERSON",
                        hash_id_number("012345678901", settings.hmac_pepper),
                        "CONFIRMED", settings.demo_now + timedelta(hours=2), "ON_TIME")
    tickets = InMemoryTicketRepository([ticket])
    if failure == "db":
        def fail_connect(*args, **kwargs):
            raise psycopg.OperationalError(MARKER)
        monkeypatch.setattr(pg.psycopg, "connect", fail_connect)
        tickets = PgTicketRepository("postgresql://synthetic-unused")

    def fail_decode(image):
        if failure == "vision":
            raise LookupError(MARKER)
        raise RuntimeError(MARKER)

    vision = RealVisionClient(ai_loader=lambda: SimpleNamespace(decode_qr_text=fail_decode))
    service = VerificationService(tickets, InMemoryIdentityRepository([]),
                                  InMemorySessionLogRepository(), settings)
    app = create_app()
    app.dependency_overrides[get_verification_service] = lambda: service
    app.dependency_overrides[get_vision] = lambda: vision
    monkeypatch.setattr("app.api.v1.qr.decode_image", lambda data: data)
    client = TestClient(app, raise_server_exceptions=False)
    sid = client.post("/api/v1/sessions").json()["session_id"]
    response = client.post(f"/api/v1/sessions/{sid}/ticket", data={"ticket_code": ticket.ticket_id})
    if failure != "db":
        assert response.status_code == 200 and response.json()["status"] == "TICKET_OK"
        response = client.post(f"/api/v1/sessions/{sid}/identity",
                               files={"image": ("synthetic.jpg", MARKER.encode(), "image/jpeg")})
    assert response.status_code == expected
    assert "result" not in response.json()
    assert MARKER not in response.text + console.getvalue()
    rows = [json.loads(line) for line in console.getvalue().splitlines()]
    assert any(row.get("status") == expected for row in rows)
    if failure != "unexpected":
        error = next(row for row in rows if row.get("event") == "technical_error")
        assert error["error_type"] == "AppError"
        assert error["error_code"] == ("INTERNAL_ERROR" if failure == "db" else "QR_UNREADABLE")


def test_launcher_installs_secure_config_before_app_import(monkeypatch):
    from app import serve

    calls = []
    monkeypatch.setattr(serve.uvicorn, "run", lambda *a, **kw: calls.append((a, kw)))
    monkeypatch.setattr(sys, "argv", ["app.serve", "--port", "8123"])
    serve.main()
    args, kwargs = calls[0]
    assert args == ("app.main:app",)
    assert kwargs["log_config"] is secure.LOGGING_CONFIG
    assert kwargs["access_log"] is False
    assert kwargs["port"] == 8123
    assert secure.LOGGING_CONFIG["formatters"]["safe"]["()"] is secure.SafeFormatter


def test_launcher_startup_exception_exits_without_raw_traceback(monkeypatch, capsys):
    from app import serve

    def fail(*args, **kwargs):
        raise RuntimeError(MARKER)

    monkeypatch.setattr(serve.uvicorn, "run", fail)
    monkeypatch.setattr(sys, "argv", ["app.serve"])
    with pytest.raises(SystemExit) as exc:
        serve.main()
    assert exc.value.code == 1
    captured = capsys.readouterr()
    assert MARKER not in captured.out + captured.err
    assert json.loads(captured.err)["error_type"] == "RuntimeError"


def test_uvicorn_config_real_console_in_fresh_process():
    import subprocess
    from pathlib import Path

    code = '''
import logging
import uvicorn
from app.core.logging import LOGGING_CONFIG
uvicorn.Config("unused:app", log_config=LOGGING_CONFIG, access_log=False)
for name in ("uvicorn", "uvicorn.error", "app.synthetic"):
    logging.getLogger(name).error("SYNTHETIC_SECRET_MARKER")
assert not logging.getLogger("uvicorn.access").handlers
'''
    result = subprocess.run([sys.executable, "-B", "-c", code], check=True,
                            capture_output=True, text=True, cwd=Path(__file__).resolve().parents[2])
    assert MARKER not in result.stdout + result.stderr
    rows = [json.loads(line) for line in result.stderr.splitlines()]
    assert len(rows) == 3
    assert all(row["level"] == "ERROR" and row["event"] == "application_log" for row in rows)


def test_exception_chain_and_cached_text_are_not_serialized() -> None:
    formatter_type = getattr(secure, "SafeFormatter", logging.Formatter)
    try:
        try:
            raise ValueError(MARKER)
        except ValueError as exc:
            raise RuntimeError(MARKER) from exc
    except RuntimeError:
        record = logging.LogRecord("uvicorn.error", logging.ERROR, __file__, 1,
                                   "Exception in ASGI application", (), sys.exc_info())
    record.exc_text = f"cached {MARKER}"
    record.stack_info = MARKER
    assert MARKER not in formatter_type().format(record)
