import os
from datetime import UTC, datetime

import pytest

psycopg = pytest.importorskip("psycopg")
from app.db import pg
from app.db.repositories.pg_repos import (
    PgIdentityRepository,
    PgSessionLogRepository,
    PgTicketRepository,
)
from app.db.repositories.session_repo import SessionLogEntry

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="Không có TEST_DATABASE_URL (Postgres)")

@pytest.fixture
def db(postgres_fixture) -> str:
    postgres_fixture.clear_logs()
    return postgres_fixture.url


def test_ticket_found_with_flight_data(db: str, postgres_fixture) -> None:
    with postgres_fixture.cancelled_flight_ticket() as code:
        t = PgTicketRepository(db).get_by_id(code)
        assert t is not None
        assert (t.flight_status, t.booking_status) == ("CANCELLED", "CONFIRMED")


def test_ticket_missing_is_none(db: str) -> None:
    assert PgTicketRepository(db).get_by_id("KHONG-CO") is None


def test_identity_found_and_missing(db: str) -> None:
    repo = PgIdentityRepository(db)
    assert repo.get_by_id("MID000001").face_ref == "data/faces/MID000001.npy"
    assert repo.get_by_id("MI9") is None


def test_session_log_roundtrip_and_clear(db: str) -> None:
    repo = PgSessionLogRepository(db)
    repo.clear()
    repo.add(
        SessionLogEntry(
            session_id="s1",
            result="FAIL",
            created_at=datetime.now(UTC),
            ticket_id="TK000002",
            id_number_masked="********8901",
            fail_reason="ID_MISMATCH",
            latency={"total_ms": 12.3, "db_lookup_ms": 0.4},
        )
    )
    rows = repo.list_recent(10)
    assert rows[0].fail_reason == "ID_MISMATCH"
    assert rows[0].latency == {"db_lookup_ms": 0.4, "total_ms": 12.3}
    assert repo.clear() == 1
    assert repo.list_recent(10) == []


def test_bad_connection_is_503() -> None:
    from app.core.errors import AppError

    with pytest.raises(AppError) as exc, pg.connect("postgresql://x:y@127.0.0.1:1/none"):
        pass
    assert exc.value.status_code == 503


def test_seed_mapping_and_repeat_are_exact(postgres_fixture):
    from app.core.security import hash_id_number
    from app.services.id_normalizer import normalize_id

    from backend.tests.fixtures.postgres import PEPPER, connection, verify_rows
    from scripts.db import seed_mock_data_test as seed

    with connection(postgres_fixture.url) as conn:
        verify_rows(conn, postgres_fixture.expected)
        assert conn.execute("SELECT count(*) FROM tickets").fetchone()[0] == 53
        for row in postgres_fixture.identities.values():
            # Seed and Backend must use exactly the same test HMAC inputs.
            assert hash_id_number(normalize_id(row["id_number"]), PEPPER) == (
                seed.hash_id_number(row["id_number"], PEPPER))
        seed.seed_base_50(conn=conn, pepper=PEPPER, commit=False)
        seed.seed_test_fixtures(conn=conn, commit=False)
        verify_rows(conn, postgres_fixture.expected)
