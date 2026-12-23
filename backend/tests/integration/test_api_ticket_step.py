import pytest
from app.api.deps import get_verification_service
from app.core.config import Settings, get_settings
from app.db.repositories.demo_data import DEMO_NOW, build_demo_data
from app.db.repositories.identity_repo import InMemoryIdentityRepository
from app.db.repositories.session_repo import InMemorySessionLogRepository
from app.db.repositories.ticket_repo import InMemoryTicketRepository
from app.main import app
from app.services.verification_service import VerificationService
from fastapi.testclient import TestClient

PEPPER = "p" * 32


@pytest.fixture
def client():
    tickets, identities = build_demo_data(PEPPER)
    settings = Settings(_env_file=None, hmac_pepper=PEPPER, demo_now=DEMO_NOW)
    service = VerificationService(
        InMemoryTicketRepository(tickets),
        InMemoryIdentityRepository(identities),
        InMemorySessionLogRepository(),
        settings,
    )
    app.dependency_overrides[get_verification_service] = lambda: service
    yield TestClient(app)
    app.dependency_overrides.clear()


def _new_session(client) -> str:
    return client.post("/api/v1/sessions").json()["session_id"]


def _send_ticket(client, sid: str, code: str):
    return client.post(f"/api/v1/sessions/{sid}/ticket", data={"ticket_code": code})


def test_valid_ticket_moves_to_ticket_ok(client):
    r = _send_ticket(client, _new_session(client), "TK0001")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "TICKET_OK"
    assert body["ticket"]["ticket_id"] == "TK0001"
    assert body["result"] is None
    assert "hash" not in r.text.lower()  # không lộ hash hay số định danh


def test_unknown_ticket_is_fail_with_http_200(client):
    r = _send_ticket(client, _new_session(client), "TK9999")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "DONE"
    assert body["result"]["result"] == "FAIL"
    assert body["result"]["fail_code"] == "TICKET_NOT_FOUND"
    assert body["result"]["fail_message"] == "Không tìm thấy vé"
    assert body["ticket"] is None


def test_ticket_outside_checkin_window_is_time_invalid(client):
    r = _send_ticket(client, _new_session(client), "TK0003")
    assert r.json()["result"]["fail_code"] == "TICKET_TIME_INVALID"


def test_missing_ticket_code_is_422_invalid_request(client):
    sid = _new_session(client)
    r = client.post(f"/api/v1/sessions/{sid}/ticket")
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "INVALID_REQUEST"


def test_unknown_session_is_404(client):
    r = _send_ticket(client, "khong-co", "TK0001")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "SESSION_NOT_FOUND"


def test_second_ticket_call_is_409_invalid_state(client):
    sid = _new_session(client)
    _send_ticket(client, sid, "TK0001")
    r = _send_ticket(client, sid, "TK0001")
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "INVALID_STATE"


def test_ticket_endpoint_unavailable_outside_dev(monkeypatch):
    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.setenv("USE_DB", "false")
    get_settings.cache_clear()
    try:
        client = TestClient(app)
        sid = _new_session(client)
        r = _send_ticket(client, sid, "TK0001")
        assert r.status_code == 503
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()