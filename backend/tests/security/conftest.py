from collections.abc import Callable, Iterator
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
def full_flow(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[], str]]:
    """Trả hàm chạy trọn luồng 8 bước bằng AI giả và dữ liệu RAM; hàm trả session_id."""
    settings = Settings(
        hmac_pepper=PEPPER,
        app_env="dev",
        use_db=False,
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
        InMemoryIdentityRepository([IdentityRecord("MI01", "NGUYEN VAN A", "h", "data/faces/MI01.npy")]),
        InMemorySessionLogRepository(),
        settings,
    )
    app.dependency_overrides[get_verification_service] = lambda: service
    app.dependency_overrides[get_vision] = lambda: StubVisionClient()
    app.dependency_overrides[get_embedding_loader] = lambda: (lambda face_ref: None)
    session_service.clear_all_sessions()
    client = TestClient(app)

    def run() -> str:
        sid = client.post("/api/v1/sessions").json()["session_id"]
        client.post(f"/api/v1/sessions/{sid}/ticket", data={"ticket_code": "TK000001"})
        client.post(f"/api/v1/sessions/{sid}/identity", data={"qr_text": QR})
        client.post(f"/api/v1/sessions/{sid}/liveness", files=FRAMES)
        done = client.post(f"/api/v1/sessions/{sid}/face", files=IMG)
        assert done.json()["result"]["result"] == "PASS"
        return sid

    yield run
    for dep in (get_verification_service, get_vision, get_embedding_loader):
        app.dependency_overrides.pop(dep, None)
    session_service.clear_all_sessions()
