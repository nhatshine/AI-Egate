from collections.abc import Iterator
from datetime import datetime
from typing import Any

import pytest
from app.core.config import Settings
from app.core.enums import ErrorCode, FailCode, Result, SessionStatus
from app.core.errors import AppError
from app.core.security import hash_id_number
from app.db.repositories.identity_repo import IdentityRecord, InMemoryIdentityRepository
from app.db.repositories.session_repo import InMemorySessionLogRepository
from app.db.repositories.ticket_repo import InMemoryTicketRepository
from app.services import session as session_service
from app.services.id_normalizer import normalize_id
from app.services.rule_engine import IdentityInfo, TicketInfo
from app.services.ticket_validator import VN_TZ
from app.services.verification_service import VerificationService
from app.services.vision_client import StubVisionClient

PEPPER = "pepper-thu-nghiem-123456"
ID_NUMBER = "012345678901"
NAME = "NGUYEN VAN A"
DEMO_NOW = datetime(2026, 11, 20, 7, 0, tzinfo=VN_TZ)  # chuyến bay 09:00: trong cửa sổ làm thủ tục


def _load(face_ref: str | None) -> None:
    return None


def _service(
    with_identity: bool = True,
) -> tuple[VerificationService, InMemorySessionLogRepository]:
    ticket = TicketInfo(
        ticket_id="TK000001",
        passenger_name=NAME,
        id_number_hash=hash_id_number(normalize_id(ID_NUMBER), PEPPER),
        booking_status="CONFIRMED",
        departure_time=datetime(2026, 11, 20, 9, 0, tzinfo=VN_TZ),
        flight_status="ON_TIME",
    )
    identities = [IdentityRecord("MI01", NAME, "h", "faces/a.npy")] if with_identity else []
    logs = InMemorySessionLogRepository()
    settings = Settings(hmac_pepper=PEPPER, app_env="dev", demo_now=DEMO_NOW)
    service = VerificationService(
        InMemoryTicketRepository([ticket]), InMemoryIdentityRepository(identities), logs, settings
    )
    return service, logs


def _identity_ok(service: VerificationService, **qr_ms: float) -> str:
    sid = session_service.create_session().session_id
    service.submit_ticket(sid, "TK000001", qr_ms.get("ticket"))
    service.submit_identity(sid, IdentityInfo(id_number=ID_NUMBER, name=NAME), "MI01", qr_ms.get("identity"))
    return sid


def _liveness_ok(service: VerificationService, stub: StubVisionClient) -> str:
    sid = _identity_ok(service)
    service.submit_liveness(sid, [object()], stub)
    return sid


def _raiser(code: ErrorCode, status: int):
    def fail(*args: Any) -> None:
        raise AppError(code, "x", status)

    return fail


@pytest.fixture(autouse=True)
def _clean() -> Iterator[None]:
    session_service.clear_all_sessions()
    yield
    session_service.clear_all_sessions()


def test_full_pass_logs_masked_id_and_all_latency() -> None:
    service, logs = _service()
    stub = StubVisionClient()
    sid = _liveness_ok(service, stub)
    assert session_service.get_session(sid).status is SessionStatus.LIVENESS_OK
    out = service.submit_face(sid, object(), stub, _load)
    assert out.status is SessionStatus.DONE
    assert out.result is not None and out.result.result is Result.PASS
    assert out.result.latency.liveness_ms is not None
    assert out.result.latency.face_verify_ms is not None
    entry = logs.list_recent()[0]
    assert (entry.result, entry.id_number_masked) == ("PASS", "********8901")
    assert session_service.get_session(sid).identity is None
    assert session_service.get_result(sid) == out.result


def test_liveness_fail_ends_session() -> None:
    service, _ = _service()
    sid = _identity_ok(service)
    out = service.submit_liveness(sid, [object()], StubVisionClient(liveness=False))
    assert out.status is SessionStatus.DONE
    assert out.result is not None and out.result.fail_code is FailCode.LIVENESS_FAIL


def test_face_below_threshold_is_mismatch() -> None:
    service, _ = _service()
    stub = StubVisionClient(similarity=0.1)
    sid = _liveness_ok(service, stub)
    out = service.submit_face(sid, object(), stub, _load)
    assert out.result is not None and out.result.fail_code is FailCode.FACE_MISMATCH


def test_nan_score_is_mismatch_never_pass() -> None:
    service, _ = _service()
    stub = StubVisionClient(similarity=float("nan"))
    sid = _liveness_ok(service, stub)
    out = service.submit_face(sid, object(), stub, _load)
    assert out.result is not None and out.result.result is Result.FAIL


def test_face_before_liveness_is_409() -> None:
    service, _ = _service()
    sid = _identity_ok(service)
    with pytest.raises(AppError) as exc:
        service.submit_face(sid, object(), StubVisionClient(), _load)
    assert exc.value.status_code == 409


def test_liveness_technical_error_keeps_state() -> None:
    service, _ = _service()
    stub = StubVisionClient()
    stub.liveness_passed = _raiser(ErrorCode.LIVENESS_INSUFFICIENT_DATA, 422)  # type: ignore[method-assign]
    sid = _identity_ok(service)
    with pytest.raises(AppError):
        service.submit_liveness(sid, [object()], stub)
    assert session_service.get_session(sid).status is SessionStatus.IDENTITY_OK


def test_missing_reference_identity_is_500_and_keeps_state() -> None:
    service, _ = _service(with_identity=False)
    stub = StubVisionClient()
    sid = _liveness_ok(service, stub)
    with pytest.raises(AppError) as exc:
        service.submit_face(sid, object(), stub, _load)
    assert exc.value.status_code == 500
    assert session_service.get_session(sid).status is SessionStatus.LIVENESS_OK


def test_face_not_detected_allows_retry() -> None:
    service, _ = _service()
    stub = StubVisionClient()
    sid = _liveness_ok(service, stub)
    stub.face_similarity = _raiser(ErrorCode.FACE_NOT_DETECTED, 422)  # type: ignore[method-assign]
    with pytest.raises(AppError):
        service.submit_face(sid, object(), stub, _load)
    assert session_service.get_session(sid).status is SessionStatus.LIVENESS_OK
    del stub.face_similarity  # trả về bản gốc của class
    out = service.submit_face(sid, object(), stub, _load)
    assert out.result is not None and out.result.result is Result.PASS


def test_uncalibrated_threshold_is_503_and_keeps_state() -> None:
    service, _ = _service()
    stub = StubVisionClient()
    sid = _liveness_ok(service, stub)
    stub.face_threshold = _raiser(ErrorCode.INTERNAL_ERROR, 503)  # type: ignore[method-assign]
    with pytest.raises(AppError) as exc:
        service.submit_face(sid, object(), stub, _load)
    assert exc.value.status_code == 503
    assert session_service.get_session(sid).status is SessionStatus.LIVENESS_OK


def test_qr_times_are_recorded() -> None:
    service, _ = _service()
    stub = StubVisionClient()
    sid = _identity_ok(service, ticket=12.3, identity=8.5)
    service.submit_liveness(sid, [object()], stub)
    out = service.submit_face(sid, object(), stub, _load)
    assert out.result is not None
    assert out.result.latency.qr_ticket_ms == 12.3
    assert out.result.latency.qr_identity_ms == 8.5
