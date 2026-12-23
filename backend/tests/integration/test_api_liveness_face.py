from collections.abc import Iterator
from datetime import datetime

import pytest
from app.api.deps import get_embedding_loader, get_verification_service, get_vision
from app.core.config import Settings
from app.core.security import hash_id_number
from app.db.repositories.identity_repo import IdentityRecord, InMemoryIdentityRepository
from app.db.repositories.session_repo import InMemorySessionLogRepository
from app.db.repositories.ticket_repo import InMemoryTicketRepository
from app.main import app
from app.services import session as session_service
from app.services.id_normalizer import normalize_id
from app.services.rule_engine import TicketInfo
from app.services.ticket_validator import VN_TZ
from app.services.verification_service import VerificationService
from app.services.vision_client import StubVisionClient
from fastapi.testclient import TestClient

PEPPER = "pepper-thu-nghiem-123456"
QR = "CCCD|MI01|012345678901|NGUYEN VAN A|2000-01-01|M"
FRAMES = [("frames", (f"f{i}.jpg", b"x", "image/jpeg")) for i in range(3)]
IMG = {"image": ("face.jpg", b"x", "image/jpeg")}


@pytest.fixture
def ctx(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[TestClient, StubVisionClient]]:
    settings = Settings(
        hmac_pepper=PEPPER,
        app_env="dev",
        demo_now=datetime(2026, 11, 20, 7, 0, tzinfo=VN_TZ),
    )
    monkeypatch.setattr("app.api.deps.get_settings", lambda: settings)
    monkeypatch.setattr("app.api.v1.qr.get_settings", lambda: settings)
    monkeypatch.setattr("app.api.v1.liveness.decode_frames", lambda blobs: blobs)
    monkeypatch.setattr("app.api.v1.face.decode_image", lambda data: data)
    ticket = TicketInfo(
        ticket_id="TK000001",
        passenger_name="NGUYEN VAN A",
        id_number_hash=hash_id_number(normalize_id("012345678901"), PEPPER),
        booking_status="CONFIRMED",
        departure_time=datetime(2026, 11, 20, 9, 0, tzinfo=VN_TZ),
        flight_status="ON_TIME",
    )
    service = VerificationService(
        InMemoryTicketRepository([ticket]),
        InMemoryIdentityRepository([IdentityRecord("MI01", "NGUYEN VAN A", "h", "faces/a.npy")]),
        InMemorySessionLogRepository(),
        settings,
    )
    stub = StubVisionClient()
    app.dependency_overrides[get_verification_service] = lambda: service
    app.dependency_overrides[get_vision] = lambda: stub
    app.dependency_overrides[get_embedding_loader] = lambda: (lambda face_ref: None)
    session_service.clear_all_sessions()
    yield TestClient(app), stub
    for dep in (get_verification_service, get_vision, get_embedding_loader):
        app.dependency_overrides.pop(dep, None)
    session_service.clear_all_sessions()


def _identity_ok(client: TestClient) -> str:
    sid = client.post("/api/v1/sessions").json()["session_id"]
    client.post(f"/api/v1/sessions/{sid}/ticket", data={"ticket_code": "TK000001"})
    client.post(f"/api/v1/sessions/{sid}/identity", data={"qr_text": QR})
    return sid


def test_full_flow_pass_and_result_endpoint(ctx) -> None:
    client, _ = ctx
    sid = _identity_ok(client)
    live = client.post(f"/api/v1/sessions/{sid}/liveness", files=FRAMES)
    assert live.status_code == 200
    assert live.json()["status"] == "LIVENESS_OK"
    face = client.post(f"/api/v1/sessions/{sid}/face", files=IMG)
    assert face.status_code == 200
    body = face.json()
    assert body["status"] == "DONE"
    assert body["result"]["result"] == "PASS"
    assert body["result"]["latency"]["liveness_ms"] is not None
    assert body["result"]["latency"]["face_verify_ms"] is not None
    assert client.get(f"/api/v1/sessions/{sid}/result").json() == body["result"]


def test_liveness_before_identity_is_409(ctx) -> None:
    client, _ = ctx
    sid = client.post("/api/v1/sessions").json()["session_id"]
    res = client.post(f"/api/v1/sessions/{sid}/liveness", files=FRAMES)
    assert res.status_code == 409


def test_liveness_without_frames_is_422(ctx) -> None:
    client, _ = ctx
    sid = _identity_ok(client)
    res = client.post(f"/api/v1/sessions/{sid}/liveness")
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "INVALID_REQUEST"


def test_liveness_fail_is_200_fail(ctx) -> None:
    client, stub = ctx
    stub.liveness = False
    sid = _identity_ok(client)
    res = client.post(f"/api/v1/sessions/{sid}/liveness", files=FRAMES)
    assert res.status_code == 200
    assert res.json()["status"] == "DONE"
    assert res.json()["result"]["fail_code"] == "LIVENESS_FAIL"


def test_face_mismatch_is_200_fail(ctx) -> None:
    client, stub = ctx
    stub.similarity = 0.1
    sid = _identity_ok(client)
    client.post(f"/api/v1/sessions/{sid}/liveness", files=FRAMES)
    res = client.post(f"/api/v1/sessions/{sid}/face", files=IMG)
    assert res.status_code == 200
    assert res.json()["result"]["fail_code"] == "FACE_MISMATCH"


def test_face_requires_image(ctx) -> None:
    client, _ = ctx
    sid = _identity_ok(client)
    client.post(f"/api/v1/sessions/{sid}/liveness", files=FRAMES)
    assert client.post(f"/api/v1/sessions/{sid}/face").status_code == 422


def test_face_before_liveness_is_409(ctx) -> None:
    client, _ = ctx
    sid = _identity_ok(client)
    assert client.post(f"/api/v1/sessions/{sid}/face", files=IMG).status_code == 409
