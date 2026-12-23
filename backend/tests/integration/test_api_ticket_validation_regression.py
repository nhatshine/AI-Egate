"""Exercise repository -> Rule Engine -> HTTP contract without a database connection."""
from contextlib import contextmanager
from datetime import datetime

import pytest
from app.api.deps import get_verification_service
from app.core.config import Settings
from app.db.repositories.identity_repo import InMemoryIdentityRepository
from app.db.repositories.pg_repos import PgTicketRepository
from app.db.repositories.session_repo import InMemorySessionLogRepository
from app.main import app
from app.services.verification_service import VerificationService
from fastapi.testclient import TestClient


@pytest.fixture
def ticket_api(monkeypatch):
    def build(*, booking="CONFIRMED", flight="ON_TIME", departure="2026-11-20T10:00:00",
              demo_now="2026-11-20T08:00:00"):
        monkeypatch.setenv("DEMO_NOW", demo_now)
        monkeypatch.delenv("CHECKIN_OPENS_HOURS_BEFORE", raising=False)
        monkeypatch.delenv("CHECKIN_CLOSES_MINUTES_BEFORE", raising=False)
        settings = Settings(_env_file=None)
        row = ["SYNTHETIC_TICKET", "SYNTHETIC PERSON", "a" * 64,
               booking, datetime.fromisoformat(departure), flight]

        class Connection:
            def execute(self, query, params):
                # Pin the external DB boundary: current departure and status come from flights.
                assert "f.departure_time, f.status" in query
                assert "JOIN flights" in query
                assert params == ("SYNTHETIC_TICKET",)
                return self

            def fetchone(self):
                return tuple(row)

        @contextmanager
        def connect(url):
            assert url == "postgresql://synthetic-no-connection"
            yield Connection()

        monkeypatch.setattr("app.db.pg.connect", connect)
        service = VerificationService(
            PgTicketRepository("postgresql://synthetic-no-connection"),
            InMemoryIdentityRepository(), InMemorySessionLogRepository(), settings,
        )
        monkeypatch.setitem(app.dependency_overrides, get_verification_service, lambda: service)
        return TestClient(app), row, service.logs

    return build


def submit(client):
    sid = client.post("/api/v1/sessions").json()["session_id"]
    response = client.post(f"/api/v1/sessions/{sid}/ticket",
                           data={"ticket_code": "SYNTHETIC_TICKET"})
    assert response.status_code == 200
    return response.json()


@pytest.mark.parametrize(
    ("booking", "flight", "expected"),
    [
        ("CONFIRMED", "ON_TIME", None),
        ("CONFIRMED", "DELAYED", None),
        ("CONFIRMED", "BOARDING", None),
        ("CANCELLED", "ON_TIME", "TICKET_INVALID_STATUS"),
        ("CONFIRMED", "CANCELLED", "TICKET_INVALID_STATUS"),
        ("CONFIRMED", None, "TICKET_INVALID_STATUS"),
        ("CONFIRMED", "UNKNOWN", "TICKET_INVALID_STATUS"),
        (None, "ON_TIME", "TICKET_INVALID_STATUS"),
    ],
)
def test_ticket_and_flight_status_keep_http_contract(ticket_api, booking, flight, expected):
    client, _, logs = ticket_api(booking=booking, flight=flight)
    body = submit(client)
    if expected is None:
        assert body["status"] == "TICKET_OK"
        assert body["result"] is None
        assert body["ticket"]["departure_time"] == "2026-11-20T10:00:00"
        assert logs.list_recent() == []
    else:
        assert body["status"] == "DONE"
        assert body["ticket"] is None
        assert body["result"]["result"] == "FAIL"
        assert body["result"]["fail_code"] == expected
        assert body["result"]["fail_message"] == "Vé đã bị hủy hoặc không còn hiệu lực"
        assert len(logs.list_recent()) == 1
        assert logs.list_recent()[0].fail_reason == expected


@pytest.mark.parametrize(
    ("demo_now", "valid"),
    [
        ("2026-11-20T06:59:59.999999", False),
        ("2026-11-20T07:00:00", True),
        ("2026-11-20T09:30:00", True),
        ("2026-11-20T09:30:00.000001", False),
        ("2026-11-20T00:00:00Z", True),
        ("2026-11-20T02:30:00Z", True),
        ("2026-11-20T08:00:00+07:00", True),
    ],
)
def test_demo_now_timezone_and_inclusive_boundaries(ticket_api, demo_now, valid):
    client, _, _ = ticket_api(demo_now=demo_now)
    body = submit(client)
    assert body["status"] == ("TICKET_OK" if valid else "DONE")
    if valid:
        assert body["result"] is None
    else:
        assert body["result"]["fail_code"] == "TICKET_TIME_INVALID"
        assert body["result"]["fail_message"] == "Vé không hợp lệ theo thời gian"


def test_delayed_flight_reads_updated_database_departure(ticket_api):
    client, row, _ = ticket_api(flight="DELAYED")
    assert submit(client)["status"] == "TICKET_OK"
    # Simulate an updated DB row; each new lookup must use it, not an original schedule.
    row[4] = datetime(2026, 11, 20, 12, 0)
    body = submit(client)
    assert body["status"] == "DONE"
    assert body["result"]["fail_code"] == "TICKET_TIME_INVALID"
