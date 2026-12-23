"""Luồng xác thực thật, phần chưa cần AI: tra vé (bước 2), kiểm tra vé,
so số định danh và họ tên (bước 4).

Các hàm quyết định lấy từ rule_engine (cùng nơi với decide()) nên kết quả nhất quán.
Service chỉ lo: kiểm tra thứ tự bước, đo thời gian, ghi nhật ký kết quả và
xóa dữ liệu nhạy cảm khi phiên kết thúc.
"""
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from app.core.config import Settings
from app.core.enums import FAIL_MESSAGES, ErrorCode, FailCode, Result, SessionStatus
from app.core.errors import AppError
from app.core.security import mask_id
from app.db.repositories.identity_repo import IdentityRepository
from app.db.repositories.session_repo import SessionLogEntry, SessionLogRepository
from app.db.repositories.ticket_repo import TicketRepository
from app.schemas.session import Latency, SessionResult
from app.schemas.ticket import TicketPreview
from app.services import session as session_service
from app.services.id_normalizer import normalize_id
from app.services.rule_engine import (
    Decision,
    IdentityInfo,
    check_liveness,
    check_text_match,
    check_ticket,
    decide,
)
from app.services.ticket_validator import VN_TZ, CheckinWindow
from app.services.vision_client import VisionClient


@dataclass(frozen=True)
class StepOutcome:
    """Kết quả một bước. `result` chỉ có khi phiên đã kết thúc (hiện tại: FAIL)."""

    status: SessionStatus
    result: SessionResult | None = None
    ticket: TicketPreview | None = None


class VerificationService:
    def __init__(
        self,
        tickets: TicketRepository,
        identities: IdentityRepository,
        logs: SessionLogRepository,
        settings: Settings,
    ) -> None:
        self._tickets = tickets
        self._identities = identities  # dùng ở bước so khuôn mặt (chưa làm)
        self._logs = logs
        self._settings = settings

    @property
    def logs(self) -> SessionLogRepository:
        """Nhật ký kết quả, cho endpoint admin đọc và wipe_service xóa."""
        return self._logs
    
    # ---- Bước 2: tra vé và kiểm tra vé -------------------------------------------
    def submit_ticket(
        self, session_id: str, ticket_id: str, qr_ms: float | None = None
    ) -> StepOutcome:
        session_service.start_ticket_timing(session_id)
        with session_service.session_access(session_id) as rec:
            self._require_status(rec, SessionStatus.CREATED)
            rec.timer.values["qr_ticket_ms"] = qr_ms
            with rec.timer.measure("db_lookup_ms"):
                rec.ticket = self._tickets.get_by_id(ticket_id.strip())
            code = check_ticket(rec.ticket, self._now(), self._window())
            with session_service.accept_result(rec):
                if code is not None:
                    return self._fail(rec, code)
                rec.status = SessionStatus.TICKET_OK
                preview = TicketPreview(
                    ticket_id=rec.ticket.ticket_id, departure_time=rec.ticket.departure_time
                )
                return StepOutcome(rec.status, ticket=preview)

    # ---- Bước 4: so số định danh và họ tên ---------------------------------------
    def submit_identity(
        self,
        session_id: str,
        identity: IdentityInfo,
        mock_identity_id: str | None = None,
        qr_ms: float | None = None,
    ) -> StepOutcome:
        with session_service.session_access(session_id) as rec:
            self._require_status(rec, SessionStatus.TICKET_OK)
            if rec.ticket is None:
                raise AppError(ErrorCode.INTERNAL_ERROR, "Phiên thiếu thông tin vé", 500)
            rec.identity = identity
            rec.mock_identity_id = mock_identity_id
            rec.timer.values["qr_identity_ms"] = qr_ms
            with rec.timer.measure("text_match_ms"):
                code = check_text_match(rec.ticket, identity, self._settings.hmac_pepper)
            with session_service.accept_result(rec):
                if code is not None:
                    return self._fail(rec, code)
                rec.status = SessionStatus.IDENTITY_OK
                return StepOutcome(rec.status)


    # ---- Bước 5: liveness ---------------------------------------------------------
    def submit_liveness(
        self, session_id: str, frames: Sequence[Any], vision: VisionClient
    ) -> StepOutcome:
        with session_service.session_access(session_id) as rec:
            self._require_status(rec, SessionStatus.IDENTITY_OK)
            with rec.timer.measure("liveness_ms"):
                passed = vision.liveness_passed(frames)  # lỗi kỹ thuật: AppError
            code = check_liveness(passed)
            with session_service.accept_result(rec):
                if code is not None:
                    return self._fail(rec, code)
                rec.status = SessionStatus.LIVENESS_OK
                return StepOutcome(rec.status)

    # ---- Bước 6 và 7: so khuôn mặt, Rule Engine quyết định PASS/FAIL -------------
    def submit_face(
        self,
        session_id: str,
        image: Any,
        vision: VisionClient,
        load_embedding: Callable[[str | None], Any],
    ) -> StepOutcome:
        with session_service.session_access(session_id) as rec:
            self._require_status(rec, SessionStatus.LIVENESS_OK)
            if rec.ticket is None or rec.identity is None:
                raise AppError(ErrorCode.INTERNAL_ERROR, "Phiên thiếu dữ liệu các bước trước", 500)
            threshold = vision.face_threshold()  # chưa hiệu chuẩn: 503
            record = self._identities.get_by_id(rec.mock_identity_id) if rec.mock_identity_id else None
            if record is None:
                raise AppError(
                    ErrorCode.INTERNAL_ERROR, "Không có dữ liệu tham chiếu của định danh", 500
                )
            with rec.timer.measure("face_verify_ms"):
                reference = load_embedding(record.face_ref)
                score = vision.face_similarity(image, reference)
            decision = decide(
                ticket=rec.ticket,
                identity=rec.identity,
                liveness_passed=True,  # đã qua bước liveness
                face_score=score,
                now=self._now(),
                pepper=self._settings.hmac_pepper,
                face_threshold=threshold,
                window=self._window(),
            )
            with session_service.accept_result(rec):
                return self._finish(rec, decision)


    # ---- Nội bộ -------------------------------------------------------------------
    def _now(self) -> datetime:
        return self._settings.demo_now or datetime.now(VN_TZ)

    def _window(self) -> CheckinWindow:
        return CheckinWindow(
            opens_before=timedelta(hours=self._settings.checkin_opens_hours_before),
            closes_before=timedelta(minutes=self._settings.checkin_closes_minutes_before),
        )

    @staticmethod
    def _require_status(
        rec: session_service.SessionRecord, expected: SessionStatus
    ) -> None:
        if rec.status is not expected:
            raise AppError(ErrorCode.INVALID_STATE, "Gọi sai thứ tự bước", 409)

    def _fail(self, rec: session_service.SessionRecord, code: FailCode) -> StepOutcome:
        rec.timer.freeze()
        result = SessionResult(
            session_id=rec.session_id,
            result=Result.FAIL,
            fail_code=code,
            fail_message=FAIL_MESSAGES[code],
            latency=Latency(**rec.timer.as_dict()),
        )
        self._log(rec, result)
        rec.status = SessionStatus.DONE
        rec.result = result  # giữ lại để GET /sessions/{id}/result trả được
        rec.identity = None  # hủy số định danh thô ngay khi phiên kết thúc
        return StepOutcome(rec.status, result)


    def _finish(self, rec: session_service.SessionRecord, decision: Decision) -> StepOutcome:
        rec.timer.freeze()
        latency = Latency(**rec.timer.as_dict())
        if decision.fail_code is None:
            result = SessionResult(session_id=rec.session_id, result=Result.PASS, latency=latency)
        else:
            result = SessionResult(
                session_id=rec.session_id,
                result=Result.FAIL,
                fail_code=decision.fail_code,
                fail_message=decision.fail_message,
                latency=latency,
            )
        self._log(rec, result)
        rec.status = SessionStatus.DONE
        rec.result = result
        rec.identity = None  # hủy số định danh thô ngay khi phiên kết thúc
        return StepOutcome(rec.status, result)


    def _log(self, rec: session_service.SessionRecord, result: SessionResult) -> None:
        masked = None
        if rec.identity is not None:
            normalized = normalize_id(rec.identity.id_number)
            masked = mask_id(normalized) if normalized else None
        try:
            self._logs.add(
                SessionLogEntry(
                    session_id=rec.session_id,
                    result=result.result.value,
                    created_at=rec.created_at,
                    ticket_id=rec.ticket.ticket_id if rec.ticket else None,
                    id_number_masked=masked,
                    fail_reason=result.fail_code.value if result.fail_code else None,
                    latency=result.latency.model_dump(exclude_none=True),
                )
            )
        except Exception:
            rec.timer.discard_finish()
            raise
