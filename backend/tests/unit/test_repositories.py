from datetime import datetime

from app.db.repositories.demo_data import DEMO_NOW, build_demo_data
from app.db.repositories.identity_repo import InMemoryIdentityRepository
from app.db.repositories.session_repo import (
    InMemorySessionLogRepository,
    SessionLogEntry,
)
from app.db.repositories.ticket_repo import InMemoryTicketRepository

PEPPER = "p" * 32


def _repos():
    tickets, identities = build_demo_data(PEPPER)
    return InMemoryTicketRepository(tickets), InMemoryIdentityRepository(identities)


def _entry(session_id: str) -> SessionLogEntry:
    return SessionLogEntry(
        session_id=session_id, result="PASS", created_at=datetime(2026, 12, 1, 9, 0, 0)
    )


def test_ticket_repo_finds_known_ticket_and_none_for_unknown():
    tickets, _ = _repos()
    ticket = tickets.get_by_id("TK0001")
    assert ticket is not None and ticket.passenger_name == "NGUYEN VAN AN"
    assert tickets.get_by_id("TK9999") is None


def test_identity_repo_finds_known_identity_and_none_for_unknown():
    _, identities = _repos()
    identity = identities.get_by_id("MID000001")
    assert identity is not None and identity.face_ref == "data/faces/MID000001.npy"
    assert identities.get_by_id("khong-co") is None


def test_same_person_shares_hash_and_different_people_do_not():
    tickets, identities = _repos()
    a = tickets.get_by_id("TK0001")
    b = tickets.get_by_id("TK0002")
    assert a.id_number_hash == identities.get_by_id("MID000001").id_number_hash
    assert a.id_number_hash != b.id_number_hash


def test_demo_data_covers_status_and_time_cases():
    tickets, _ = _repos()
    assert tickets.get_by_id("TK0005").booking_status == "CANCELLED"
    assert tickets.get_by_id("TK0004").departure_time < DEMO_NOW
    assert tickets.get_by_id("TK0003").departure_time > DEMO_NOW


def test_session_log_lists_newest_first_and_respects_limit():
    repo = InMemorySessionLogRepository()
    for sid in ("a", "b", "c"):
        repo.add(_entry(sid))
    assert [e.session_id for e in repo.list_recent()] == ["c", "b", "a"]
    assert [e.session_id for e in repo.list_recent(limit=2)] == ["c", "b"]


def test_session_log_clear_empties_repo():
    repo = InMemorySessionLogRepository()
    repo.add(_entry("a"))
    repo.clear()
    assert repo.list_recent() == []


def test_session_log_entry_has_no_raw_id_field():
    assert not hasattr(_entry("a"), "id_number")