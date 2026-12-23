"""Bước 2 của luồng: nhập mã vé hoặc quét ảnh QR vé, rồi kiểm tra vé."""
from time import perf_counter
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, UploadFile
from starlette.concurrency import run_in_threadpool

from app.api.deps import get_verification_service, get_vision
from app.core.enums import ErrorCode
from app.core.errors import AppError
from app.schemas.ticket import TicketStepResponse
from app.services import session as session_service
from app.services.image_input import decode_image, read_limited
from app.services.qr_payload import parse_ticket_qr
from app.services.verification_service import VerificationService
from app.services.vision_client import VisionClient

router = APIRouter(prefix="/sessions", tags=["ticket"])


@router.post("/{session_id}/ticket", response_model=TicketStepResponse)
async def submit_ticket(
    session_id: str,
    service: Annotated[VerificationService, Depends(get_verification_service)],
    vision: Annotated[VisionClient, Depends(get_vision)],
    ticket_code: Annotated[str | None, Form()] = None,
    image: Annotated[UploadFile | None, File()] = None,
):
    """Bước 2: nhận mã vé (nhập tay) HOẶC ảnh QR vé; đúng một trong hai.

    Ảnh QR không đọc được trả 422 `QR_UNREADABLE`, phiên giữ nguyên (TC08).
    Vé không hợp lệ vẫn trả HTTP 200 kèm `result` FAIL (kết quả nghiệp vụ).
    """
    if (ticket_code is None) == (image is None):
        raise AppError(ErrorCode.INVALID_REQUEST, "Gửi mã vé hoặc ảnh QR, không gửi cả hai", 422)
    session_service.start_ticket_timing(session_id)
    qr_ms: float | None = None
    if image is not None:
        data = await read_limited(image)
        started = perf_counter()
        text = vision.decode_qr_text(decode_image(data))
        qr_ms = round((perf_counter() - started) * 1000, 1)
        ticket_code = parse_ticket_qr(text)
    assert ticket_code is not None
    outcome = await run_in_threadpool(service.submit_ticket, session_id, ticket_code, qr_ms)
    return TicketStepResponse(
        session_id=session_id,
        status=outcome.status,
        ticket=outcome.ticket,
        result=outcome.result,
    )
