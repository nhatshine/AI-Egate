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
VALID_QR = "CCCD|MID000001|001099000001|NGUYEN VAN AN|01011999|M"
OTHER_PERSON_QR = "CCCD|MID000002|001099000002|TRAN THI BINH|02021999|F"
WRONG_NAME_QR = "CCCD|MID000001|001099000001|NGUYEN VAN BAO|01011999|M"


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


def _session_with_ticket(client) -> str:
    sid = _new_session(client)
    client.post(f"/api/v1/sessions/{sid}/ticket", data={"ticket_code": "TK0001"})
    return sid


def _send_identity(client, sid: str, qr_text: str):
    return client.post(f"/api/v1/sessions/{sid}/identity", data={"qr_text": qr_text})


def test_matching_identity_moves_to_identity_ok(client):
    r = _send_identity(client, _session_with_ticket(client), VALID_QR)
    assert r.status_code == 200
    assert r.json()["status"] == "IDENTITY_OK" and r.json()["result"] is None


def test_tc02_other_persons_qr_is_id_mismatch(client):
    r = _send_identity(client, _session_with_ticket(client), OTHER_PERSON_QR)
    body = r.json()
    assert r.status_code == 200 and body["status"] == "DONE"
    assert body["result"]["fail_code"] == "ID_MISMATCH"
    assert body["result"]["fail_message"] == "Số định danh không khớp"


def test_tc03_wrong_name_is_name_mismatch(client):
    r = _send_identity(client, _session_with_ticket(client), WRONG_NAME_QR)
    assert r.json()["result"]["fail_code"] == "NAME_MISMATCH"


def test_tc08_unreadable_qr_is_422_and_session_stays_ticket_ok(client):
    sid = _session_with_ticket(client)
    r = _send_identity(client, sid, "khong-phai-qr")
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "QR_UNREADABLE"
    assert client.get(f"/api/v1/sessions/{sid}").json()["status"] == "TICKET_OK"
    # Phiên giữ nguyên nên quét lại được:
    assert _send_identity(client, sid, VALID_QR).json()["status"] == "IDENTITY_OK"


def test_identity_before_ticket_is_409(client):
    r = _send_identity(client, _new_session(client), VALID_QR)
    assert r.status_code == 409 and r.json()["error"]["code"] == "INVALID_STATE"


def test_responses_never_contain_raw_id(client):
    r = _send_identity(client, _session_with_ticket(client), OTHER_PERSON_QR)
    assert "001099000002" not in r.text


def test_identity_endpoint_not_available_outside_dev(monkeypatch):
    monkeypatch.setenv("APP_ENV", "prod")
    get_settings.cache_clear()
    try:
        client = TestClient(app)
        sid = client.post("/api/v1/sessions").json()["session_id"]
        r = client.post(f"/api/v1/sessions/{sid}/identity", data={"qr_text": VALID_QR})
        assert r.status_code in (404, 503)  # tuyệt đối không được 200
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()