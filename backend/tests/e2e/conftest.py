"""QA-01A: real HTTP handlers/rules, synthetic identities and explicit AI stubs."""
import os
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from app.api import deps
from app.core.config import Settings
from app.core.security import hash_id_number
from app.db.repositories.identity_repo import IdentityRecord, InMemoryIdentityRepository
from app.db.repositories.pg_repos import (
    PgIdentityRepository,
    PgSessionLogRepository,
    PgTicketRepository,
)
from app.db.repositories.session_repo import InMemorySessionLogRepository
from app.db.repositories.ticket_repo import InMemoryTicketRepository
from app.main import app
from app.middleware.rate_limit import SlidingWindowLimiter
from app.services import session
from app.services.rule_engine import TicketInfo
from app.services.verification_service import VerificationService
from app.services.vision_client import StubVisionClient
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

ROOT = Path(__file__).resolve().parents[3]
PEPPER = "qa01a-synthetic-test-pepper"
TOKEN = "qa01a-synthetic-admin-token"


@pytest.fixture(params=[1, 2, 3], ids=["run1", "run2", "run3"])
def trial(request):
    return request.param


@pytest.fixture
def e2e(monkeypatch, trial, request):
    if os.environ.get("TEST_DATABASE_URL") and os.environ.get("QA_E2E_DATABASE_URL"):
        raise RuntimeError("Choose one isolated PostgreSQL profile, never both")
    # Read only non-PII fields. Dataset names/identifiers/face references are never used.
    book = load_workbook(ROOT / "data/seed/dataset_50_tickets.xlsx",
                         read_only=True, data_only=True)
    try:
        code = {1: "TK000001", 2: "TK000011", 3: "TK000021"}[trial]
        ticket_row = next(r for r in book["tickets"].values if r[0] == code)
        flight = next(r for r in book["flights"].values if r[0] == ticket_row[3])
        assert (ticket_row[5], flight[0], flight[2], flight[4]) == (
            "CONFIRMED", "VN201", "2026-11-20 08:00:00", "BOARDING",
        )
    finally:
        book.close()
    raw_id = f"99000000000{trial}"
    name = f"SYNTHETIC PERSON {trial}"
    mid = f"QA{trial}"
    ticket = TicketInfo(code, name, hash_id_number(raw_id, PEPPER), ticket_row[5],
                        datetime.fromisoformat(flight[2]), flight[4])
    identity = IdentityRecord(mid, name, ticket.id_number_hash, "synthetic-unused.npy")
    url = os.environ.get("QA_E2E_DATABASE_URL")
    schema = None
    if url:
        info = conninfo_to_dict(url)
        # Fail closed before ANY connection/DDL; never accept a demo or remote URL.
        assert (info.get("host"), info.get("port"), info.get("dbname"), info.get("user")) == (
            "127.0.0.1", "55439", "qa01a_test", "qa01a",
        ), "QA E2E requires the dedicated local QA container"
        assert not (set(info) - {"host", "port", "dbname", "user", "password"})
        schema = "qa01a_" + uuid4().hex
        with psycopg.connect(url, connect_timeout=3) as conn:
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))

        def cleanup_schema():
            with psycopg.connect(url, connect_timeout=3) as conn:
                conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))

        # Pytest finalizers also run when any subsequent fixture setup fails.
        request.addfinalizer(cleanup_schema)
        isolated = make_conninfo(url, options=f"-csearch_path={schema}")
        with psycopg.connect(isolated, connect_timeout=3) as conn:
            # Only this newly-created schema is in search_path (no public fallback).
            conn.execute((ROOT / "db/schema.sql").read_text(encoding="utf-8"))
            conn.execute("INSERT INTO flights VALUES (%s,%s,%s,%s,%s)", flight)
            conn.execute("INSERT INTO tickets VALUES (%s,%s,%s,%s,%s,%s)",
                         (code, name, ticket.id_number_hash, flight[0], ticket_row[4],
                          ticket.booking_status))
            conn.execute("INSERT INTO mock_identities VALUES (%s,%s,%s,%s,%s,%s)",
                         (mid, name, "2000-01-01", "M", ticket.id_number_hash,
                          identity.face_ref))
        repositories = (PgTicketRepository(isolated), PgIdentityRepository(isolated),
                        PgSessionLogRepository(isolated))
    else:
        repositories = (InMemoryTicketRepository([ticket]),
                        InMemoryIdentityRepository([identity]), InMemorySessionLogRepository())
    pg_fixture = None
    pepper = PEPPER
    departure = "2026-11-20T08:00:00"
    if os.environ.get("TEST_DATABASE_URL"):
        from backend.tests.fixtures.postgres import PEPPER as TEST_PEPPER

        pg_fixture = request.getfixturevalue("postgres_fixture")
        pg_fixture.clear_logs()
        case = request.node.callspec.params["tc"]
        code = {1: "TK000002", 2: "TK000012", 3: "TK000022"}[trial]
        mid = {1: "MID000002", 2: "MID000012", 3: "MID000022"}[trial]
        if case in ("TC03", "TC06", "CANCELLED_FLIGHT"):
            mid = "MID000001"
        if case == "TC03":
            code = "TK_TEST_TC03"
        elif case == "TC06":
            code = "TK_TEST_06E" if trial == 1 else "TK_TEST_06L"
        elif case == "CANCELLED_TICKET":
            code, mid = "TK000032", "MID000032"
        elif case == "CANCELLED_FLIGHT":
            stack = ExitStack()
            request.addfinalizer(stack.close)
            code = stack.enter_context(pg_fixture.cancelled_flight_ticket())
        source_identity = pg_fixture.identities[mid]
        raw_id, name = source_identity["id_number"], source_identity["name"]
        source_ticket = pg_fixture.expected["tickets"].get(code)
        flight_id = source_ticket[2] if source_ticket else "VN210"
        departure = pg_fixture.expected["flights"][flight_id][1].isoformat()
        repositories = (PgTicketRepository(pg_fixture.url), PgIdentityRepository(pg_fixture.url),
                        PgSessionLogRepository(pg_fixture.url))
        pepper = TEST_PEPPER
    settings = Settings(_env_file=None, app_env="dev", hmac_pepper=pepper, admin_token=TOKEN,
                        demo_now=("2026-11-20T08:00:00+07:00" if pg_fixture else
                                  "2026-11-20T07:00:00+07:00"), vision_mode="stub",
                        session_ttl_seconds=120, session_cleanup_interval_seconds=1,
                        admin_rate_limit_per_minute=30,
                        use_db=bool(url or pg_fixture), checkin_opens_hours_before=3,
                        checkin_closes_minutes_before=30)
    service = VerificationService(*repositories, settings)
    stub = StubVisionClient()  # Existing stub scores/threshold; no calibration changes.
    monkeypatch.setattr(deps, "get_settings", lambda: settings)
    monkeypatch.setattr("app.services.session.get_settings", lambda: settings)
    monkeypatch.setattr("app.main.get_settings", lambda: settings)
    monkeypatch.setattr("app.main.get_vision_client", lambda: stub)
    monkeypatch.setattr("app.main.close_vision_client", stub.close)
    limiter = SlidingWindowLimiter(settings.admin_rate_limit_per_minute)
    monkeypatch.setattr("app.middleware.rate_limit.get_admin_limiter", lambda: limiter)
    # Deliberate image-decoding boundary stub: payloads contain no face/QR images.
    for module in ("tickets", "qr", "face"):
        monkeypatch.setattr(f"app.api.v1.{module}.decode_image", lambda data: data)
    monkeypatch.setattr("app.api.v1.liveness.decode_frames", lambda blobs: blobs)
    overrides = app.dependency_overrides.copy()
    app.dependency_overrides[deps.get_verification_service] = lambda: service
    app.dependency_overrides[deps.get_vision] = lambda: stub
    app.dependency_overrides[deps.get_embedding_loader] = lambda: (lambda ref: None)
    session.clear_all_sessions()
    try:
        with TestClient(app) as client:
            yield (client, stub, settings, code, f"CCCD|{mid}|{raw_id}|{name}|2000-01-01|M",
                   {"postgres": bool(pg_fixture), "departure": departure})
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(overrides)
        session.clear_all_sessions()
