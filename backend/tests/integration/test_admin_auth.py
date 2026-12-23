from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from app.api.deps import get_verification_service
from app.core.config import Settings
from app.db.repositories.demo_data import build_demo_data
from app.db.repositories.identity_repo import InMemoryIdentityRepository
from app.db.repositories.session_repo import InMemorySessionLogRepository, SessionLogEntry
from app.db.repositories.ticket_repo import InMemoryTicketRepository
from app.main import app
from app.services import session as session_service
from app.services.verification_service import VerificationService
from fastapi.testclient import TestClient

TOKEN = "token-admin-thu-nghiem-123"
PEPPER = "pepper-thu-nghiem-123456"
HEAD = {"X-Admin-Token": TOKEN}


@pytest.fixture
def ctx(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[tuple[TestClient, InMemorySessionLogRepository]]:
    settings = Settings(admin_token=TOKEN, hmac_pepper=PEPPER, app_env="dev")
    monkeypatch.setattr("app.api.deps.get_settings", lambda: settings)
    tickets, identities = build_demo_data(PEPPER)
    logs = InMemorySessionLogRepository()
    service = VerificationService(
        InMemoryTicketRepository(tickets),
        InMemoryIdentityRepository(identities),
        logs,
        settings,
    )
    app.dependency_overrides[get_verification_service] = lambda: service
    session_service.clear_all_sessions()
    yield TestClient(app), logs
    app.dependency_overrides.pop(get_verification_service, None)
    session_service.clear_all_sessions()


def _entry(session_id: str) -> SessionLogEntry:
    return SessionLogEntry(
        session_id=session_id,
        result="FAIL",
        created_at=datetime.now(UTC),
        ticket_id="TK000001",
        id_number_masked="****1234",
        fail_reason="ID_MISMATCH",
        latency={"total_ms": 12.5},
    )


def test_admin_endpoints_reject_missing_token(
    ctx: tuple[TestClient, InMemorySessionLogRepository],
) -> None:
    client, _ = ctx
    assert client.get("/api/v1/admin/sessions").status_code == 401
    assert client.post("/api/v1/admin/wipe").status_code == 401


def test_admin_endpoints_reject_wrong_token(
    ctx: tuple[TestClient, InMemorySessionLogRepository],
) -> None:
    client, _ = ctx
    bad = {"X-Admin-Token": "sai-token"}
    assert client.get("/api/v1/admin/sessions", headers=bad).status_code == 401
    assert client.post("/api/v1/admin/wipe", headers=bad).status_code == 401


def test_list_sessions_empty(ctx: tuple[TestClient, InMemorySessionLogRepository]) -> None:
    client, _ = ctx
    res = client.get("/api/v1/admin/sessions", headers=HEAD)
    assert res.status_code == 200
    assert res.json() == {"items": []}


def test_list_sessions_returns_masked_entries_newest_first(
    ctx: tuple[TestClient, InMemorySessionLogRepository],
) -> None:
    client, logs = ctx
    logs.add(_entry("a"))
    logs.add(_entry("b"))
    res = client.get("/api/v1/admin/sessions?limit=1", headers=HEAD)
    items = res.json()["items"]
    assert [i["session_id"] for i in items] == ["b"]
    assert items[0]["id_number_masked"] == "****1234"
    assert items[0]["latency"] == {"total_ms": 12.5}


def test_list_sessions_rejects_bad_limit(
    ctx: tuple[TestClient, InMemorySessionLogRepository],
) -> None:
    client, _ = ctx
    assert client.get("/api/v1/admin/sessions?limit=0", headers=HEAD).status_code == 422
    assert client.get("/api/v1/admin/sessions?limit=999", headers=HEAD).status_code == 422


def test_wipe_clears_sessions_and_logs(
    ctx: tuple[TestClient, InMemorySessionLogRepository],
) -> None:
    client, logs = ctx
    session_service.create_session()
    logs.add(_entry("a"))
    logs.add(_entry("b"))

    res = client.post("/api/v1/admin/wipe", headers=HEAD)

    assert res.status_code == 200
    assert res.json() == {"sessions_cleared": 1, "log_entries_cleared": 2}
    assert client.get("/api/v1/admin/sessions", headers=HEAD).json() == {"items": []}
    # Gọi lần hai vẫn an toàn
    assert client.post("/api/v1/admin/wipe", headers=HEAD).json() == {
        "sessions_cleared": 0,
        "log_entries_cleared": 0,
    }


def test_metrics_requires_token(
    ctx: tuple[TestClient, InMemorySessionLogRepository],
) -> None:
    client, _ = ctx
    assert client.get("/api/v1/admin/metrics").status_code == 401


def test_metrics_empty(ctx: tuple[TestClient, InMemorySessionLogRepository]) -> None:
    client, _ = ctx
    body = client.get("/api/v1/admin/metrics", headers=HEAD).json()
    assert body["total_sessions"] == 0
    assert body["latency"]["total_ms"] == {"count": 0, "median_ms": None, "p95_ms": None}


def test_metrics_with_entries(
    ctx: tuple[TestClient, InMemorySessionLogRepository],
) -> None:
    client, logs = ctx
    logs.add(_entry("a"))  # FAIL, total_ms = 12.5
    body = client.get("/api/v1/admin/metrics", headers=HEAD).json()
    assert (body["total_sessions"], body["fail_count"], body["pass_count"]) == (1, 1, 0)
    assert body["latency"]["total_ms"]["median_ms"] == 12.5
    assert body["latency"]["total_ms"]["p95_ms"] == 12.5