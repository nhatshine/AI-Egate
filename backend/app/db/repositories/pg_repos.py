"""Bản PostgreSQL của ba repository. Giữ đúng giao diện (Protocol) của bản RAM."""
from app.db import pg
from app.db.repositories.identity_repo import IdentityRecord
from app.db.repositories.session_repo import SessionLogEntry
from app.services.rule_engine import TicketInfo

_LATENCY_COLUMNS = (
    "qr_ticket_ms",
    "db_lookup_ms",
    "qr_identity_ms",
    "text_match_ms",
    "liveness_ms",
    "face_verify_ms",
    "total_ms",
)

_TICKET_SQL = """
    SELECT t.ticket_id, t.passenger_name, t.id_number_hash, t.booking_status,
           f.departure_time, f.status
    FROM tickets t JOIN flights f ON f.flight_id = t.flight_id
    WHERE t.ticket_id = %s
"""

_IDENTITY_SQL = """
    SELECT mock_identity_id, name, id_number_hash, face_ref
    FROM mock_identities WHERE mock_identity_id = %s
"""

_INSERT_SQL = f"""
    INSERT INTO verification_sessions
      (session_id, ticket_id, id_number_masked, verification_result, fail_reason,
       {", ".join(_LATENCY_COLUMNS)}, created_at)
    VALUES (%s, %s, %s, %s, %s, {", ".join(["%s"] * len(_LATENCY_COLUMNS))}, %s)
"""

_RECENT_SQL = f"""
    SELECT session_id, verification_result, created_at, ticket_id, id_number_masked,
           fail_reason, {", ".join(_LATENCY_COLUMNS)}
    FROM verification_sessions ORDER BY created_at DESC, session_id DESC LIMIT %s
"""


class PgTicketRepository:
    def __init__(self, database_url: str) -> None:
        self._url = database_url

    def get_by_id(self, ticket_id: str) -> TicketInfo | None:
        with pg.connect(self._url) as conn:
            row = conn.execute(_TICKET_SQL, (ticket_id,)).fetchone()
        if row is None:
            return None
        return TicketInfo(
            ticket_id=row[0],
            passenger_name=row[1],
            id_number_hash=row[2],
            booking_status=row[3] or "",  # cột NOT NULL, phòng thủ thêm
            departure_time=row[4],
            flight_status=row[5],
        )


class PgIdentityRepository:
    def __init__(self, database_url: str) -> None:
        self._url = database_url

    def get_by_id(self, mock_identity_id: str) -> IdentityRecord | None:
        with pg.connect(self._url) as conn:
            row = conn.execute(_IDENTITY_SQL, (mock_identity_id,)).fetchone()
        if row is None:
            return None
        return IdentityRecord(
            mock_identity_id=row[0], name=row[1], id_number_hash=row[2], face_ref=row[3]
        )


class PgSessionLogRepository:
    def __init__(self, database_url: str) -> None:
        self._url = database_url

    def add(self, entry: SessionLogEntry) -> None:
        latency = [entry.latency.get(col) for col in _LATENCY_COLUMNS]
        with pg.connect(self._url) as conn:
            conn.execute(
                _INSERT_SQL,
                (
                    entry.session_id,
                    entry.ticket_id,
                    entry.id_number_masked,
                    entry.result,
                    entry.fail_reason,
                    *latency,
                    entry.created_at,
                ),
            )

    def list_recent(self, limit: int = 50) -> list[SessionLogEntry]:
        with pg.connect(self._url) as conn:
            rows = conn.execute(_RECENT_SQL, (limit,)).fetchall()
        return [
            SessionLogEntry(
                session_id=r[0],
                result=r[1],
                created_at=r[2],
                ticket_id=r[3],
                id_number_masked=r[4],
                fail_reason=r[5],
                latency={
                    col: float(v) for col, v in zip(_LATENCY_COLUMNS, r[6:], strict=True) if v is not None
                },
            )
            for r in rows
        ]

    def clear(self) -> int:
        # Xóa nhật ký xác thực; KHÔNG đụng tickets/flights/mock_identities (dữ liệu nguồn).
        with pg.connect(self._url) as conn:
            return conn.execute("DELETE FROM verification_sessions").rowcount