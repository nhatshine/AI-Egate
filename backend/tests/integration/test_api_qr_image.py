from collections.abc import Iterator

import pytest
from app.api.deps import get_verification_service, get_vision
from app.core.config import Settings
from app.db.repositories.demo_data import build_demo_data
from app.db.repositories.identity_repo import InMemoryIdentityRepository
from app.db.repositories.session_repo import InMemorySessionLogRepository
from app.db.repositories.ticket_repo import InMemoryTicketRepository
from app.main import app
from app.services import session as session_service
from app.services.verification_service import VerificationService
from app.services.vision_client import StubVisionClient
from fastapi.testclient import TestClient

PEPPER = "pepper-thu-nghiem-123456"
IMG = {"image": ("qr.jpg", b"giong-anh", "image/jpeg")}


@pytest.fixture
def ctx(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[TestClient, StubVisionClient]]:
    settings = Settings(hmac_pepper=PEPPER, app_env="dev")
    monkeypatch.setattr("app.api.deps.get_settings", lambda: settings)
    monkeypatch.setattr("app.api.v1.qr.get_settings", lambda: settings)
    monkeypatch.setattr("app.api.v1.tickets.decode_image", lambda data: data)
    monkeypatch.setattr("app.api.v1.qr.decode_image", lambda data: data)
    tickets, identities = build_demo_data(PEPPER)
    service = VerificationService(
        InMemoryTicketRepository(tickets),
        InMemoryIdentityRepository(identities),
        InMemorySessionLogRepository(),
        settings,
    )
    stub = StubVisionClient()
    app.dependency_overrides[get_verification_service] = lambda: service
    app.dependency_overrides[get_vision] = lambda: stub
    session_service.clear_all_sessions()
    yield TestClient(app), stub
    app.dependency_overrides.pop(get_verification_service, None)
    app.dependency_overrides.pop(get_vision, None)
    session_service.clear_all_sessions()


def _sid(client: TestClient) -> str:
    return client.post("/api/v1/sessions").json()["session_id"]


def test_ticket_requires_exactly_one_input(ctx) -> None:
    client, _ = ctx
    sid = _sid(client)
    assert client.post(f"/api/v1/sessions/{sid}/ticket").status_code == 422
    both = client.post(
        f"/api/v1/sessions/{sid}/ticket", data={"ticket_code": "TK0001"}, files=IMG
    )
    assert both.status_code == 422
    assert both.json()["error"]["code"] == "INVALID_REQUEST"


def test_ticket_image_unreadable_keeps_session(ctx) -> None:
    client, stub = ctx
    stub.qr_text = None
    sid = _sid(client)
    res = client.post(f"/api/v1/sessions/{sid}/ticket", files=IMG)
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "QR_UNREADABLE"
    assert client.get(f"/api/v1/sessions/{sid}").json()["status"] == "CREATED"


def test_ticket_image_wrong_qr_type_is_unreadable(ctx) -> None:
    client, stub = ctx
    stub.qr_text = "CCCD|MI01|012345678901|NGUYEN VAN A|2000-01-01|M"
    res = client.post(f"/api/v1/sessions/{_sid(client)}/ticket", files=IMG)
    assert res.status_code == 422
    assert "012345678901" not in res.text


def test_ticket_image_not_found_is_fail_200(ctx) -> None:
    client, stub = ctx
    stub.qr_text = "TICKET|TK9999|VN201|12A|A|012345678901"
    res = client.post(f"/api/v1/sessions/{_sid(client)}/ticket", files=IMG)
    assert res.status_code == 200
    assert res.json()["result"]["fail_code"] == "TICKET_NOT_FOUND"
    assert "012345678901" not in res.text


def test_identity_requires_exactly_one_input(ctx) -> None:
    client, _ = ctx
    sid = _sid(client)
    assert client.post(f"/api/v1/sessions/{sid}/identity").status_code == 422
    both = client.post(
        f"/api/v1/sessions/{sid}/identity", data={"qr_text": "x"}, files=IMG
    )
    assert both.status_code == 422


def test_identity_image_unreadable_is_422(ctx) -> None:
    client, stub = ctx
    stub.qr_text = None
    res = client.post(f"/api/v1/sessions/{_sid(client)}/identity", files=IMG)
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "QR_UNREADABLE"


def test_identity_image_wrong_state_is_409(ctx) -> None:
    client, stub = ctx
    stub.qr_text = "CCCD|MI01|012345678901|NGUYEN VAN A|2000-01-01|M"
    res = client.post(f"/api/v1/sessions/{_sid(client)}/identity", files=IMG)
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "INVALID_STATE"
    assert "012345678901" not in res.text


def test_identity_text_path_blocked_outside_dev(
    ctx, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _ = ctx
    prod = Settings(hmac_pepper=PEPPER, app_env="prod")
    monkeypatch.setattr("app.api.v1.qr.get_settings", lambda: prod)
    res = client.post(
        f"/api/v1/sessions/{_sid(client)}/identity", data={"qr_text": "x"}
    )
    assert res.status_code == 404