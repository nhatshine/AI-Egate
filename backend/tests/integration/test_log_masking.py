import logging
from datetime import datetime, timedelta

import pytest
from app.api.deps import get_verification_service, get_vision
from app.core.config import Settings
from app.core.security import hash_id_number
from app.db.repositories.identity_repo import IdentityRecord, InMemoryIdentityRepository
from app.db.repositories.session_repo import InMemorySessionLogRepository
from app.db.repositories.ticket_repo import InMemoryTicketRepository
from app.main import app
from app.services.rule_engine import TicketInfo
from app.services.verification_service import VerificationService
from app.services.vision_client import StubVisionClient
from fastapi.testclient import TestClient

client = TestClient(app)
RAW_ID = "012345678901"


def test_raw_id_number_never_appears_in_logs_or_response(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime(2026, 11, 20, 7)
    settings = Settings(_env_file=None, use_db=False, app_env="dev", hmac_pepper="synthetic-pepper",
                        demo_now=now)
    name = "SYNTHETIC PERSON"
    ticket = TicketInfo("SYNTHETIC_TICKET", name, hash_id_number(RAW_ID, settings.hmac_pepper),
                        "CONFIRMED", now + timedelta(hours=2), "ON_TIME")
    service = VerificationService(
        InMemoryTicketRepository([ticket]),
        InMemoryIdentityRepository([IdentityRecord("MI01", name, "synthetic-hash", None)]),
        InMemorySessionLogRepository(), settings,
    )
    monkeypatch.setattr("app.api.v1.qr.get_settings", lambda: settings)
    monkeypatch.setitem(app.dependency_overrides, get_verification_service, lambda: service)
    monkeypatch.setitem(app.dependency_overrides, get_vision, lambda: StubVisionClient())
    caplog.set_level(logging.DEBUG)
    session_id = client.post("/api/v1/sessions").json()["session_id"]
    ticket_response = client.post(f"/api/v1/sessions/{session_id}/ticket",
                                  data={"ticket_code": ticket.ticket_id})
    assert ticket_response.status_code == 200
    assert ticket_response.json()["status"] == "TICKET_OK"
    res = client.post(
        f"/api/v1/sessions/{session_id}/identity",
        data={"qr_text": f"CCCD|MI01|{RAW_ID}|{name}|2099-01-01|M"},
    )
    assert res.status_code == 200
    assert res.json()["status"] == "IDENTITY_OK"
    assert RAW_ID not in res.text
    assert RAW_ID not in caplog.text
