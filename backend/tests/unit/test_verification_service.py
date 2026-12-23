import time

import pytest
from app.core.config import Settings
from app.core.enums import ErrorCode, FailCode, Result, SessionStatus
from app.core.errors import AppError
from app.db.repositories.demo_data import DEMO_NOW, build_demo_data
from app.db.repositories.identity_repo import InMemoryIdentityRepository
from app.db.repositories.session_repo import InMemorySessionLogRepository
from app.db.repositories.ticket_repo import InMemoryTicketRepository
from app.services import session as session_service
from app.services.rule_engine import IdentityInfo
from app.services.verification_service import VerificationService

PEPPER = "p" * 32


@pytest.fixture
def env():
    tickets, identities = build_demo_data(PEPPER)
    logs = InMemorySessionLogRepository()
    settings = Settings(_env_file=None, hmac_pepper=PEPPER, demo_now=DEMO_NOW)
    service = VerificationService(
        InMemoryTicketRepository(tickets),
        InMemoryIdentityRepository(identities),
        logs,
        settings,
    )
    return service, logs


def _new_session() -> str:
    return session_service.create_session().session_id


def _session_with_ticket(service, ticket_id: str = "TK0001") -> str:
    sid = _new_session()
    assert service.submit_ticket(sid, ticket_id).status is SessionStatus.TICKET_OK
    return sid


# ---- TC04: không tìm thấy vé ----------------------------------------------------
def test_tc04_ticket_not_found(env):
    service, logs = env
    out = service.submit_ticket(_new_session(), "TK9999")
    assert out.status is SessionStatus.DONE
    assert out.result.result is Result.FAIL
    assert out.result.fail_code is FailCode.TICKET_NOT_FOUND
    assert out.result.fail_message == "Không tìm thấy vé"
    assert out.result.latency.db_lookup_ms is not None
    entry = logs.list_recent()[0]
    assert entry.fail_reason == "TICKET_NOT_FOUND" and entry.ticket_id is None


# ---- TC06: sai thời gian (chưa mở và đã bay) --------------------------------------
def test_tc06_too_early_is_time_invalid(env):
    service, _ = env
    out = service.submit_ticket(_new_session(), "TK0003")
    assert out.result.fail_code is FailCode.TICKET_TIME_INVALID
    assert out.result.fail_message == "Vé không hợp lệ theo thời gian"


def test_tc06_already_departed_is_time_invalid(env):
    service, _ = env
    out = service.submit_ticket(_new_session(), "TK0004")
    assert out.result.fail_code is FailCode.TICKET_TIME_INVALID


def test_cancelled_ticket_is_invalid_status(env):
    service, _ = env
    out = service.submit_ticket(_new_session(), "TK0005")
    assert out.result.fail_code is FailCode.TICKET_INVALID_STATUS


# ---- Vé hợp lệ -------------------------------------------------------------------
def test_valid_ticket_moves_to_ticket_ok_without_result(env):
    service, logs = env
    sid = _new_session()
    out = service.submit_ticket(sid, "TK0001")
    assert out.status is SessionStatus.TICKET_OK and out.result is None
    assert session_service.get_session(sid).status is SessionStatus.TICKET_OK
    assert logs.list_recent() == []  # phiên đang chạy chưa ghi nhật ký


# ---- TC02 / TC03: so số định danh và họ tên ---------------------------------------
def test_tc02_other_persons_id_is_id_mismatch(env):
    service, logs = env
    sid = _session_with_ticket(service)
    out = service.submit_identity(
        sid, IdentityInfo(id_number="001099000002", name="TRAN THI BINH"), "MID000002"
    )
    assert out.result.fail_code is FailCode.ID_MISMATCH
    assert out.result.fail_message == "Số định danh không khớp"
    entry = logs.list_recent()[0]
    assert entry.ticket_id == "TK0001"
    assert entry.id_number_masked == "********0002"
    assert "001099000002" not in repr(entry)


def test_tc03_right_id_wrong_name_is_name_mismatch(env):
    service, _ = env
    sid = _session_with_ticket(service)
    out = service.submit_identity(
        sid, IdentityInfo(id_number="001099000001", name="NGUYEN VAN BAO")
    )
    assert out.result.fail_code is FailCode.NAME_MISMATCH
    assert out.result.fail_message == "Họ tên không khớp"


def test_matching_identity_moves_to_identity_ok(env):
    service, logs = env
    sid = _session_with_ticket(service)
    out = service.submit_identity(
        sid, IdentityInfo(id_number="001099000001", name="NGUYEN VAN AN"), "MID000001"
    )
    assert out.status is SessionStatus.IDENTITY_OK and out.result is None
    rec = session_service.get_session(sid)
    assert rec.mock_identity_id == "MID000001"
    assert logs.list_recent() == []


def test_unparseable_id_is_id_mismatch(env):
    service, _ = env
    sid = _session_with_ticket(service)
    out = service.submit_identity(sid, IdentityInfo(id_number="abc", name="NGUYEN VAN AN"))
    assert out.result.fail_code is FailCode.ID_MISMATCH


# ---- Dữ liệu nhạy cảm và đo thời gian -------------------------------------------
def test_raw_id_is_wiped_from_session_after_fail(env):
    service, _ = env
    sid = _session_with_ticket(service)
    service.submit_identity(sid, IdentityInfo(id_number="001099000002", name="X"))
    assert session_service.get_session(sid).identity is None


def test_fail_result_reports_step_latencies(env):
    service, _ = env
    sid = _session_with_ticket(service)
    out = service.submit_identity(sid, IdentityInfo(id_number="001099000002", name="X"))
    latency = out.result.latency
    assert latency.db_lookup_ms is not None
    assert latency.text_match_ms is not None
    assert latency.total_ms is not None
    assert latency.liveness_ms is None  # bước chưa chạy thì để None


# ---- Thứ tự bước và lỗi phiên --------------------------------------------------
def test_identity_before_ticket_is_invalid_state(env):
    service, _ = env
    with pytest.raises(AppError) as exc:
        service.submit_identity(_new_session(), IdentityInfo(id_number="1", name="A"))
    assert exc.value.code is ErrorCode.INVALID_STATE and exc.value.status_code == 409


def test_ticket_twice_is_invalid_state(env):
    service, _ = env
    sid = _session_with_ticket(service)
    with pytest.raises(AppError) as exc:
        service.submit_ticket(sid, "TK0001")
    assert exc.value.code is ErrorCode.INVALID_STATE


def test_calling_after_fail_is_invalid_state(env):
    service, _ = env
    sid = _new_session()
    service.submit_ticket(sid, "TK9999")  # FAIL -> DONE
    with pytest.raises(AppError) as exc:
        service.submit_ticket(sid, "TK0001")
    assert exc.value.code is ErrorCode.INVALID_STATE


def test_unknown_session_is_not_found(env):
    service, _ = env
    with pytest.raises(AppError) as exc:
        service.submit_ticket("khong-co", "TK0001")
    assert exc.value.code is ErrorCode.SESSION_NOT_FOUND and exc.value.status_code == 404


def test_total_ms_starts_at_ticket_step_not_at_session_creation(env):
    service, _ = env
    sid = _new_session()
    time.sleep(0.3)  # người dùng đứng chờ trước khi quét vé
    out = service.submit_ticket(sid, "TK9999")
    assert out.result.latency.total_ms < 200