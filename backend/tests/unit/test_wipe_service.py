from datetime import UTC, datetime

import pytest
from app.core.errors import AppError
from app.db.repositories.session_repo import InMemorySessionLogRepository, SessionLogEntry
from app.services import session as session_service
from app.services.wipe_service import wipe_demo_data


def _entry(session_id: str) -> SessionLogEntry:
    return SessionLogEntry(
        session_id=session_id, result="FAIL", created_at=datetime.now(UTC)
    )


def test_wipe_clears_sessions_and_logs() -> None:
    session_service.clear_all_sessions()
    rec = session_service.create_session()
    logs = InMemorySessionLogRepository()
    logs.add(_entry("a"))
    logs.add(_entry("b"))

    report = wipe_demo_data(logs)

    assert report.sessions_cleared == 1
    assert report.log_entries_cleared == 2
    assert logs.list_recent() == []
    with pytest.raises(AppError):
        session_service.get_session(rec.session_id)


def test_wipe_is_idempotent() -> None:
    session_service.clear_all_sessions()
    logs = InMemorySessionLogRepository()

    first = wipe_demo_data(logs)
    second = wipe_demo_data(logs)

    assert first.sessions_cleared == 0 and first.log_entries_cleared == 0
    assert second == first