"""Controlled monotonic time, synthetic data and RAM repositories only."""
import asyncio
from contextlib import contextmanager
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from app.api.deps import get_verification_service, get_vision
from app.core.config import Settings
from app.core.enums import ErrorCode
from app.core.errors import AppError
from app.core.security import hash_id_number
from app.db.repositories.identity_repo import IdentityRecord, InMemoryIdentityRepository
from app.db.repositories.session_repo import InMemorySessionLogRepository
from app.db.repositories.ticket_repo import InMemoryTicketRepository
from app.main import create_app
from app.services import session
from app.services.rule_engine import IdentityInfo, TicketInfo
from app.services.verification_service import VerificationService
from app.services.vision_client import StubVisionClient
from fastapi.testclient import TestClient


@pytest.fixture
def flow(monkeypatch):
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr("app.core.timing.perf_counter", lambda: clock.now)
    monkeypatch.setattr("app.api.v1.tickets.perf_counter", lambda: clock.now)
    monkeypatch.setattr("app.services.session.perf_counter", lambda: clock.now)
    settings = Settings(_env_file=None, app_env="dev", use_db=False,
                        hmac_pepper="synthetic-pepper", demo_now=datetime(2026, 11, 20, 7))
    ticket = TicketInfo("SYNTHETIC_TICKET", "SYNTHETIC PERSON",
                        hash_id_number("012345678901", settings.hmac_pepper), "CONFIRMED",
                        settings.demo_now + timedelta(hours=2), "ON_TIME")
    tickets = InMemoryTicketRepository([ticket])
    lookup = tickets.get_by_id

    def timed_lookup(code):
        clock.now += .1
        return lookup(code)

    monkeypatch.setattr(tickets, "get_by_id", timed_lookup)
    logs = InMemorySessionLogRepository()
    service = VerificationService(tickets, InMemoryIdentityRepository([
        IdentityRecord("SYNTHETIC_ID", "SYNTHETIC PERSON", "synthetic-hash", None)
    ]), logs, settings)
    app = create_app()
    app.dependency_overrides[get_verification_service] = lambda: service
    app.dependency_overrides[get_vision] = lambda: StubVisionClient()
    monkeypatch.setattr("app.api.v1.tickets.decode_image", lambda data: data)
    session.clear_all_sessions()
    yield SimpleNamespace(clock=clock, service=service, logs=logs, app=app,
                          client=TestClient(app))
    session.clear_all_sessions()


@pytest.mark.parametrize("retry", [False, True])
def test_ticket_qr_includes_decode_dispatch_and_unreadable_retry(flow, monkeypatch, retry):
    clock = flow.clock
    sid = flow.client.post("/api/v1/sessions").json()["session_id"]
    clock.now = 110.0  # Ten seconds before the first ticket attempt must be excluded.
    attempts = 0

    def decode(image):
        nonlocal attempts
        attempts += 1
        clock.now += .2
        if retry and attempts == 1:
            raise AppError(ErrorCode.QR_UNREADABLE, "synthetic unreadable QR", 422)
        return "TICKET|MISSING|SYNTHETIC|1A|SYNTHETIC PERSON|012345678901"

    flow.app.dependency_overrides[get_vision] = lambda: SimpleNamespace(decode_qr_text=decode)

    async def dispatch(fn, *args):
        if fn.__name__ == "submit_ticket":
            clock.now += .3  # Controlled threadpool queue, before entering service.
        return fn(*args)

    monkeypatch.setattr("app.api.v1.tickets.run_in_threadpool", dispatch)
    upload = {"image": ("synthetic.jpg", b"synthetic", "image/jpeg")}
    if retry:
        assert flow.client.post(f"/api/v1/sessions/{sid}/ticket", files=upload).status_code == 422
        clock.now += 1.0
    response = flow.client.post(f"/api/v1/sessions/{sid}/ticket", files=upload)
    assert response.status_code == 200
    latency = response.json()["result"]["latency"]
    assert latency["total_ms"] == (1800.0 if retry else 600.0)
    assert latency["qr_ticket_ms"] == 200.0
    assert latency["db_lookup_ms"] == 100.0
    assert flow.logs.list_recent()[0].latency["total_ms"] == latency["total_ms"]


def test_direct_ticket_includes_session_lock_queue_and_early_fail(flow, monkeypatch):
    rec = session.create_session()
    flow.clock.now = 110.0
    access = session.session_access

    @contextmanager
    def queued(sid):
        flow.clock.now += .5
        with access(sid) as record:
            yield record

    monkeypatch.setattr(session, "session_access", queued)
    result = flow.service.submit_ticket(rec.session_id, "MISSING").result
    assert result.latency.total_ms == 600.0


def test_full_flow_gaps_commit_queue_and_final_log_io_freeze(flow, monkeypatch):
    rec = session.create_session()
    flow.clock.now = 110.0
    flow.service.submit_ticket(rec.session_id, "SYNTHETIC_TICKET")  # DB .1s
    flow.clock.now += 1.0
    flow.service.submit_identity(rec.session_id,
                                 IdentityInfo("012345678901", "SYNTHETIC PERSON"), "SYNTHETIC_ID")
    flow.clock.now += 1.0
    vision = StubVisionClient()
    def timed_liveness(frames):
        flow.clock.now += .3
        return True

    monkeypatch.setattr(vision, "liveness_passed", timed_liveness)
    flow.service.submit_liveness(rec.session_id, [object()], vision)
    lookup = flow.service._identities.get_by_id

    def timed_reference(identity):
        flow.clock.now += .2  # Reference lookup is outside the six component spans.
        return lookup(identity)

    monkeypatch.setattr(flow.service._identities, "get_by_id", timed_reference)
    accept = session.accept_result

    @contextmanager
    def queued(record):
        flow.clock.now += .5
        with accept(record):
            yield

    monkeypatch.setattr(session, "accept_result", queued)
    add = flow.logs.add

    def slow_add(entry):
        flow.clock.now += 5.0
        add(entry)

    monkeypatch.setattr(flow.logs, "add", slow_add)
    def load(ref):
        flow.clock.now += .4

    result = flow.service.submit_face(rec.session_id, object(), vision, load).result
    assert result.latency.model_dump() == {
        "qr_ticket_ms": None, "db_lookup_ms": 100.0, "qr_identity_ms": None,
        "text_match_ms": 0.0, "liveness_ms": 300.0, "face_verify_ms": 400.0,
        "total_ms": 3500.0,
    }
    assert flow.logs.list_recent()[0].latency["total_ms"] == 3500.0
    flow.clock.now += 10.0
    assert rec.timer.as_dict()["total_ms"] == 3500.0
    assert session.get_result(rec.session_id).latency.total_ms == 3500.0


def test_log_failure_retry_keeps_start_and_freezes_only_successful_finalization(flow, monkeypatch):
    rec = session.create_session()
    flow.clock.now = 110.0
    add = flow.logs.add

    def fail(entry):
        flow.clock.now += .5
        raise AppError(ErrorCode.INTERNAL_ERROR, "synthetic log error", 503)

    monkeypatch.setattr(flow.logs, "add", fail)
    with pytest.raises(AppError, match="synthetic log error"):
        flow.service.submit_ticket(rec.session_id, "MISSING")
    assert flow.logs.list_recent() == []
    flow.clock.now += 1.0
    monkeypatch.setattr(flow.logs, "add", add)
    result = flow.service.submit_ticket(rec.session_id, "MISSING").result
    assert result.latency.total_ms == 1700.0
    assert len(flow.logs.list_recent()) == 1


def test_first_ticket_start_is_registered_before_dispatch_can_reorder_requests(flow, monkeypatch):
    from app.api.v1 import tickets

    rec = session.create_session()
    flow.clock.now = 110.0
    queued = False
    second = None

    async def attempt():
        return await tickets.submit_ticket(rec.session_id, flow.service, StubVisionClient(),
                                            ticket_code="MISSING", image=None)

    async def dispatch(fn, *args):
        nonlocal queued, second
        if not queued:
            queued = True
            flow.clock.now += .5
            # Caller A is waiting for dispatch. Let B finish before A's worker enters.
            second = await attempt()
        return fn(*args)

    monkeypatch.setattr(tickets, "run_in_threadpool", dispatch)
    with pytest.raises(AppError) as error:
        asyncio.run(attempt())
    assert error.value.code is ErrorCode.INVALID_STATE
    assert second.result.latency.total_ms == 600.0
    assert len(flow.logs.list_recent()) == 1
