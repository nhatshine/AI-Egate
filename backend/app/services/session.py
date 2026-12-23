"""Process-local sessions: fixed UTC TTL, payload retirement and 410 tombstones.

Lock order: record operation -> commit/wipe -> store. Never acquire a record
lock while holding the store lock; never hold the store lock during AI/DB I/O.
Tombstones retain IDs until wipe/restart, not identity, ticket or result payloads.
"""
import asyncio
from _thread import RLock
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from time import perf_counter
from uuid import uuid4

from app.core.config import get_settings
from app.core.enums import FAIL_MESSAGES, ErrorCode, FailCode, Result, SessionStatus
from app.core.errors import AppError
from app.core.timing import StepTimer
from app.schemas.session import Latency, SessionResult, SessionState
from app.services.rule_engine import IdentityInfo, TicketInfo


@dataclass
class SessionRecord:
    session_id: str
    status: SessionStatus
    created_at: datetime
    expires_at: datetime
    # Trạng thái trung gian của luồng xác thực thật (verification_service điền vào).
    ticket: TicketInfo | None = None
    # Số định danh THÔ: chỉ giữ trong RAM, xóa ngay khi phiên kết thúc.
    identity: IdentityInfo | None = None
    mock_identity_id: str | None = None
    timer: StepTimer = field(default_factory=StepTimer)
    # Kết quả cuối (chỉ có khi status = DONE). SessionResult không chứa số định danh.
    result: SessionResult | None = None
    _operation_lock: RLock = field(default_factory=RLock, repr=False, compare=False)
    _users: int = field(default=0, repr=False, compare=False)

_STORE: dict[str, SessionRecord] = {}
_EXPIRED: set[str] = set()
_STORE_LOCK = RLock()
_COMMIT_LOCK = RLock()


def _now() -> datetime:
    return datetime.now(UTC)


def create_session() -> SessionRecord:
    with _COMMIT_LOCK, _STORE_LOCK:
        # Waiting behind accepted log I/O/wipe must not consume a new session's TTL.
        now = _now()
        rec = SessionRecord(
            session_id=uuid4().hex,
            status=SessionStatus.CREATED,
            created_at=now,
            expires_at=now + timedelta(seconds=get_settings().session_ttl_seconds),
        )
        _STORE[rec.session_id] = rec
    return rec


def _scrub(rec: SessionRecord) -> None:
    # Drop this session's references, not the shared repository objects.
    rec.identity = None
    rec.ticket = None
    rec.mock_identity_id = None
    rec.result = None
    rec.timer.values.clear()


def _retire(rec: SessionRecord, *, expired: bool) -> None:
    # Caller holds _STORE_LOCK. Busy/waiting workers keep a pin until finally.
    if _STORE.get(rec.session_id) is rec:
        del _STORE[rec.session_id]
        if expired:
            _EXPIRED.add(rec.session_id)
    if rec._users == 0:
        _scrub(rec)


def _lookup(session_id: str) -> SessionRecord:
    # Caller holds _STORE_LOCK.
    rec = _STORE.get(session_id)
    if rec is not None and _now() > rec.expires_at:
        _retire(rec, expired=True)
        rec = None
    if rec is None:
        if session_id in _EXPIRED:
            raise AppError(ErrorCode.SESSION_EXPIRED, "Phiên đã hết hạn, hãy bắt đầu lại", 410)
        raise AppError(ErrorCode.SESSION_NOT_FOUND, "Không tìm thấy phiên", 404)
    return rec


def get_session(session_id: str) -> SessionRecord:
    """Lookup with lazy retirement. Production readers/mutators use session_access."""
    with _STORE_LOCK:
        return _lookup(session_id)


def start_ticket_timing(session_id: str) -> None:
    """Atomically register ingress before any decode/dispatch can reorder callers.

    Only short store metadata work: no operation lock, AI or DB I/O. Clock capture
    and first-start publication share the store lock; later retries never reset it.
    """
    with _STORE_LOCK:
        rec = _lookup(session_id)
        if rec.status is not SessionStatus.CREATED:
            raise AppError(ErrorCode.INVALID_STATE, "Gọi sai thứ tự bước", 409)
        rec.timer.start_ticket(perf_counter())


def _require_current(rec: SessionRecord) -> None:
    if _lookup(rec.session_id) is not rec:
        raise AppError(ErrorCode.SESSION_NOT_FOUND, "Không tìm thấy phiên", 404)


@contextmanager
def session_access(session_id: str) -> Iterator[SessionRecord]:
    """Pin and serialize this record, including revalidation after lock waiting."""
    with _STORE_LOCK:
        rec = _lookup(session_id)
        rec._users += 1
    try:
        with rec._operation_lock:
            with _STORE_LOCK:
                _require_current(rec)
            yield rec
    finally:
        with _STORE_LOCK:
            rec._users -= 1
            if _STORE.get(session_id) is rec and _now() > rec.expires_at:
                _retire(rec, expired=True)
            elif _STORE.get(session_id) is not rec and rec._users == 0:
                _scrub(rec)


@contextmanager
def accept_result(rec: SessionRecord) -> Iterator[None]:
    """Linearization point before publishing state or business log I/O.

An acceptance before expiry may finish I/O after expiry. Wipe waits for that
I/O, then clears history. A worker invalidated by expiry/wipe cannot accept.
Caller must hold session_access for rec.
"""
    with _COMMIT_LOCK:
        with _STORE_LOCK:
            _require_current(rec)
        yield


@contextmanager
def wipe_guard() -> Iterator[None]:
    """Order log clearing against accepted final writes, without a store lock."""
    with _COMMIT_LOCK:
        yield


def cleanup_expired_sessions() -> int:
    """Retire expired payloads without accessing business history; idempotent."""
    with _STORE_LOCK:
        now = _now()
        expired = [rec for rec in _STORE.values() if now > rec.expires_at]
        for rec in expired:
            _retire(rec, expired=True)
        return len(expired)


async def run_session_cleanup(interval_seconds: float) -> None:
    """One cancellable runner owned by each app lifespan; no import-time task."""
    while True:
        await asyncio.sleep(interval_seconds)
        cleanup_expired_sessions()


def get_state(session_id: str) -> SessionState:
    with session_access(session_id) as rec:
        return SessionState(
            session_id=rec.session_id, status=rec.status,
            created_at=rec.created_at, expires_at=rec.expires_at,
        )


def get_result(session_id: str) -> SessionResult:
    """Lấy lại kết quả cuối của phiên. Phiên chưa DONE thì trả 409."""
    with session_access(session_id) as rec:
        if rec.status is not SessionStatus.DONE or rec.result is None:
            raise AppError(ErrorCode.INVALID_STATE, "Phiên chưa có kết quả", 409)
        return rec.result

def clear_all_sessions() -> int:
    """Xóa mọi phiên đang giữ trong RAM (kể cả số định danh thô). Trả số phiên đã xóa."""
    with _COMMIT_LOCK, _STORE_LOCK:
        count = len(_STORE)
        for rec in list(_STORE.values()):
            _retire(rec, expired=False)
        _EXPIRED.clear()
        return count

def finalize_mock(session_id: str, mock_fail: FailCode | None) -> SessionResult:
    with session_access(session_id) as rec, accept_result(rec):
        return _finalize_mock(rec, mock_fail)


def _finalize_mock(rec: SessionRecord, mock_fail: FailCode | None) -> SessionResult:
    """MOCK: trả kết quả giả để Nhật test giao diện. Sẽ thay bằng Rule Engine thật."""
    session_id = rec.session_id
    if rec.status == SessionStatus.DONE:
        raise AppError(ErrorCode.INVALID_STATE, "Phiên đã có kết quả", 409)
    rec.status = SessionStatus.DONE

    fake_latency = Latency(  # số giả, chỉ để hiển thị thử Latency Panel
        qr_ticket_ms=120, db_lookup_ms=15, qr_identity_ms=110,
        text_match_ms=3, liveness_ms=900, face_verify_ms=700, total_ms=1850,
    )
    if mock_fail is None:
        result = SessionResult(
            session_id=session_id, result=Result.PASS, latency=fake_latency
        )
    else:
        result = SessionResult(
            session_id=session_id,
            result=Result.FAIL,
            fail_code=mock_fail,
            fail_message=FAIL_MESSAGES[mock_fail],
            latency=fake_latency,
        )
    rec.result = result
    return result
