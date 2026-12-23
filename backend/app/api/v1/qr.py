"""Bước 3–4: nhận QR định danh rồi so số định danh và họ tên với vé.

Hai đường vào, đúng một trong hai:
- qr_text (chuỗi QR nhập tay): CHỈ ở APP_ENV=dev.
- image (ảnh QR): backend giải mã bằng module AI rồi đi qua cùng bộ tách chuỗi.
"""
from time import perf_counter
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from starlette.concurrency import run_in_threadpool

from app.api.deps import get_verification_service, get_vision
from app.core.config import get_settings
from app.core.enums import ErrorCode
from app.core.errors import AppError
from app.schemas.qr import IdentityStepResponse
from app.services.image_input import decode_image, read_limited
from app.services.qr_payload import parse_identity_qr
from app.services.rule_engine import IdentityInfo
from app.services.verification_service import VerificationService
from app.services.vision_client import VisionClient

router = APIRouter(prefix="/sessions", tags=["identity"])


@router.post("/{session_id}/identity", response_model=IdentityStepResponse)
async def submit_identity(
    session_id: str,
    service: Annotated[VerificationService, Depends(get_verification_service)],
    vision: Annotated[VisionClient, Depends(get_vision)],
    qr_text: Annotated[str | None, Form()] = None,
    image: Annotated[UploadFile | None, File()] = None,
):
    """Bước 4: so số định danh và họ tên trong QR định danh với vé của phiên.

    QR hỏng trả 422 `QR_UNREADABLE` và phiên giữ nguyên để quét lại (TC08).
    Sai số định danh/họ tên trả HTTP 200 kèm `result` FAIL (TC02, TC03).
    """
    if (qr_text is None) == (image is None):
        raise AppError(ErrorCode.INVALID_REQUEST, "Gửi chuỗi QR hoặc ảnh QR, không gửi cả hai", 422)
    qr_ms: float | None = None
    if image is not None:
        data = await read_limited(image)
        started = perf_counter()
        text = vision.decode_qr_text(decode_image(data))
        qr_ms = round((perf_counter() - started) * 1000, 1)
    else:
        if get_settings().app_env != "dev":  # đường chữ chỉ để dev/test
            raise HTTPException(status_code=404, detail="Not Found")
        text = qr_text or ""
    qr = parse_identity_qr(text)
    outcome = await run_in_threadpool(
        service.submit_identity,
        session_id,
        IdentityInfo(id_number=qr.id_number, name=qr.name),
        qr.mock_identity_id,
        qr_ms,
    )
    return IdentityStepResponse(
        session_id=session_id, status=outcome.status, result=outcome.result
    )
