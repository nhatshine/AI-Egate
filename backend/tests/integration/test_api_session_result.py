from collections.abc import Iterator

import pytest
from app.api.deps import get_verification_service
from app.core.config import Settings
from app.db.repositories.demo_data import build_demo_data
from app.db.repositories.identity_repo import InMemoryIdentityRepository
from app.db.repositories.session_repo import InMemorySessionLogRepository
from app.db.repositories.ticket_repo import InMemoryTicketRepository
from app.main import app
from app.services import session as session_service
from app.services.verification_service import VerificationService
from fastapi.testclient import TestClient

PEPPER = "pepper-thu-nghiem-123456"


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    settings = Settings(hmac_pepper=PEPPER, app_env="dev")
    monkeypatch.setattr("app.api.deps.get_settings", lambda: settings)
    tickets, identities = build_demo_data(PEPPER)
    service = VerificationService(
        InMemoryTicketRepository(tickets),
        InMemoryIdentityRepository(identities),
        InMemorySessionLogRepository(),
        settings,
    )
    app.dependency_overrides[get_verification_service] = lambda: service
    session_service.clear_all_sessions()
    yield TestClient(app)
    app.dependency_overrides.pop(get_verification_service, None)
    session_service.clear_all_sessions()


def _new_session(client: TestClient) -> str:
    return client.post("/api/v1/sessions").json()["session_id"]


def test_result_before_done_is_409(client: TestClient) -> None:
    sid = _new_session(client)
    res = client.get(f"/api/v1/sessions/{sid}/result")
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "INVALID_STATE"


def test_result_of_unknown_session_is_404(client: TestClient) -> None:
    res = client.get("/api/v1/sessions/khong-co/result")
    assert res.status_code == 404
    assert res.json()["error"]["code"] == "SESSION_NOT_FOUND"


def test_result_after_ticket_fail_matches_step_response(client: TestClient) -> None:
    sid = _new_session(client)
    step = client.post(f"/api/v1/sessions/{sid}/ticket", data={"ticket_code": "TK9999"})
    assert step.status_code == 200
    step_result = step.json()["result"]
    assert step_result["result"] == "FAIL"
    assert step_result["fail_code"] == "TICKET_NOT_FOUND"

    res = client.get(f"/api/v1/sessions/{sid}/result")
    assert res.status_code == 200
    assert res.json() == step_result


def test_result_after_mock_finalize_is_pass(client: TestClient) -> None:
    sid = _new_session(client)
    final = client.post(f"/api/v1/sessions/{sid}/finalize")
    assert final.status_code == 200

    res = client.get(f"/api/v1/sessions/{sid}/result")
    assert res.status_code == 200
    assert res.json() == final.json()
    assert res.json()["result"] == "PASS"