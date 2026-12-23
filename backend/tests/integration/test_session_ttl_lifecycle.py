"""HTTP/lifespan TTL contracts; no model inference and no real database."""
import asyncio
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from app.api.deps import get_verification_service, get_vision
from app.core.config import Settings
from app.db import pg
from app.db.repositories.pg_repos import PgSessionLogRepository
from app.main import app
from app.services import session
from app.services.vision_client import StubVisionClient
from fastapi.testclient import TestClient


@pytest.fixture
def clock(monkeypatch):
    clock = SimpleNamespace(now=datetime(2026, 11, 20, tzinfo=UTC))
    monkeypatch.setattr(session, "_now", lambda: clock.now)
    monkeypatch.setattr(session, "get_settings", lambda: Settings(_env_file=None))
    session.clear_all_sessions()
    yield clock
    session.clear_all_sessions()


def test_http_expiry_keeps_410_for_state_result_and_mock_finalize(clock, monkeypatch):
    settings = Settings(_env_file=None)
    monkeypatch.setattr("app.api.deps.get_settings", lambda: settings)
    client = TestClient(app)
    rec = session.create_session()
    clock.now = rec.expires_at
    assert client.get(f"/api/v1/sessions/{rec.session_id}").status_code == 200
    clock.now += timedelta(microseconds=1)
    session.cleanup_expired_sessions()
    for method, suffix in [("GET", ""), ("GET", "/result"), ("POST", "/finalize")]:
        response = client.request(method, f"/api/v1/sessions/{rec.session_id}{suffix}")
        assert response.status_code == 410
        assert response.json()["error"]["code"] == "SESSION_EXPIRED"
    unknown = client.get("/api/v1/sessions/unknown/result")
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "SESSION_NOT_FOUND"


def test_ticket_preview_is_snapshot_even_when_cleanup_runs_before_response(clock):
    # Reuse the real service dependency in dev, without DB or QR inference.
    from app.db.repositories.demo_data import build_demo_data
    from app.db.repositories.identity_repo import InMemoryIdentityRepository
    from app.db.repositories.session_repo import InMemorySessionLogRepository
    from app.db.repositories.ticket_repo import InMemoryTicketRepository
    from app.services.verification_service import VerificationService

    settings = Settings(_env_file=None, demo_now=clock.now)
    tickets, identities = build_demo_data(settings.hmac_pepper)
    service = VerificationService(
        InMemoryTicketRepository(tickets), InMemoryIdentityRepository(identities),
        InMemorySessionLogRepository(), settings,
    )
    ticket = next(t for t in tickets if t.ticket_id == "TK0001")
    settings.demo_now = ticket.departure_time - timedelta(hours=3)
    submit = service.submit_ticket

    def submit_then_expire(*args):
        outcome = submit(*args)
        clock.now += timedelta(seconds=121)
        session.cleanup_expired_sessions()
        return outcome

    service.submit_ticket = submit_then_expire
    app.dependency_overrides[get_verification_service] = lambda: service
    app.dependency_overrides[get_vision] = StubVisionClient
    try:
        rec = session.create_session()
        response = TestClient(app).post(
            f"/api/v1/sessions/{rec.session_id}/ticket", data={"ticket_code": "TK0001"}
        )
    finally:
        app.dependency_overrides.pop(get_verification_service, None)
        app.dependency_overrides.pop(get_vision, None)
    assert response.status_code == 200
    assert response.json()["ticket"]["ticket_id"] == "TK0001"
    assert response.json()["status"] == "TICKET_OK"


def test_cleanup_keeps_pg_history_and_admin_metrics_without_real_db(clock, monkeypatch):
    queries = []
    stored = (
        "history", "FAIL", clock.now, "TEST", "********0001", "FACE_MISMATCH",
        None, 2, None, None, None, 3, 5,
    )

    class Connection:
        def execute(self, query, args):
            assert query.lstrip().startswith("SELECT"), "TTL cleanup must never write history"
            queries.append(query)
            return self

        def fetchall(self):
            return [stored]

    @contextmanager
    def connect(_url):
        yield Connection()

    monkeypatch.setattr(pg, "connect", connect)
    settings = Settings(_env_file=None, admin_token="test-admin-token-long-enough")
    monkeypatch.setattr("app.api.deps.get_settings", lambda: settings)
    repo = PgSessionLogRepository("postgresql://unused")
    before = repo.list_recent()
    rec = session.create_session()
    session.finalize_mock(rec.session_id, None)
    clock.now += timedelta(seconds=121)
    queries.clear()
    assert session.cleanup_expired_sessions() == 1
    assert queries == []
    app.dependency_overrides[get_verification_service] = lambda: SimpleNamespace(logs=repo)
    try:
        client = TestClient(app)
        headers = {"X-Admin-Token": settings.admin_token}
        response = client.get("/api/v1/admin/metrics", headers=headers)
        logs = client.get("/api/v1/admin/sessions", headers=headers)
    finally:
        app.dependency_overrides.pop(get_verification_service, None)
    assert response.status_code == logs.status_code == 200
    assert response.json()["total_sessions"] == 1
    assert response.json()["fail_count"] == 1
    assert response.json()["latency"]["total_ms"]["p95_ms"] == 5
    assert logs.json()["items"][0]["session_id"] == "history"
    assert repo.list_recent() == before


@pytest.mark.parametrize("fail_body", [False, True])
def test_lifespan_owns_cancels_and_awaits_cleanup_even_on_error(monkeypatch, fail_body):
    from app import main

    events = []
    settings = Settings(_env_file=None, session_cleanup_interval_seconds=0.125)
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    monkeypatch.setattr(main, "close_vision_client", lambda: events.append("vision_closed"))

    async def scenario():
        started = asyncio.Event()

        async def worker(interval):
            assert interval == 0.125
            events.append("started")
            started.set()
            try:
                await asyncio.Future()
            finally:
                events.append("stopped")

        monkeypatch.setattr(main, "run_session_cleanup", worker)
        for _ in range(2):
            started.clear()
            try:
                async with main.lifespan(app):
                    await asyncio.wait_for(started.wait(), timeout=2)
                    if fail_body:
                        raise RuntimeError("synthetic body failure")
            except RuntimeError:
                assert fail_body

    asyncio.run(scenario())
    assert events == ["started", "stopped", "vision_closed"] * 2


def test_lifespan_closes_resources_when_warmup_fails(monkeypatch):
    from app import main

    events = []
    monkeypatch.setattr(main, "get_settings", lambda: Settings(_env_file=None, vision_mode="real"))

    def broken():
        raise RuntimeError("synthetic model warmup failure")

    monkeypatch.setattr(main, "get_vision_client", lambda: SimpleNamespace(warmup=broken))
    monkeypatch.setattr(main, "close_vision_client", lambda: events.append("closed"))

    async def scenario():
        with pytest.raises(RuntimeError, match="synthetic model"):
            async with main.lifespan(app):
                pytest.fail("startup must not serve after warmup failure")

    asyncio.run(scenario())
    assert events == ["closed"]


def test_cleanup_task_failure_is_awaited_propagated_and_still_closes_vision(monkeypatch):
    from app import main

    events = []
    monkeypatch.setattr(main, "get_settings", lambda: Settings(_env_file=None))
    monkeypatch.setattr(main, "close_vision_client", lambda: events.append("closed"))

    async def scenario():
        failed = asyncio.Event()

        async def tick(_interval):
            return None

        def broken_cleanup():
            events.append("cleanup_failed")
            failed.set()
            raise RuntimeError("synthetic cleanup failure")

        # Exercise the real runner, without patching asyncio for the owner/test loop.
        monkeypatch.setattr(session, "asyncio", SimpleNamespace(sleep=tick))
        monkeypatch.setattr(session, "cleanup_expired_sessions", broken_cleanup)
        with pytest.raises(RuntimeError, match="synthetic cleanup failure"):
            async with main.lifespan(app):
                await asyncio.wait_for(failed.wait(), timeout=2)

    asyncio.run(scenario())
    assert events == ["cleanup_failed", "closed"]
