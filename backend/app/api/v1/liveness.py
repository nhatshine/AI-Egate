"""Bước 5: nhận chuỗi khung hình, kiểm tra sống (chớp mắt)."""
from typing import Annotated

from fastapi import APIRouter, Depends, File, UploadFile
from starlette.concurrency import run_in_threadpool

from app.api.deps import get_verification_service, get_vision
from app.schemas.liveness import LivenessStepResponse
from app.services.image_input import decode_frames, read_frames_limited
from app.services.verification_service import StepOutcome, VerificationService
from app.services.vision_client import VisionClient

router = APIRouter(prefix="/sessions", tags=["liveness"])


@router.post("/{session_id}/liveness", response_model=LivenessStepResponse)
async def submit_liveness(
    session_id: str,
    service: Annotated[VerificationService, Depends(get_verification_service)],
    vision: Annotated[VisionClient, Depends(get_vision)],
    frames: Annotated[list[UploadFile], File()],
):
    """Bước 5: nhiều ảnh (trường `frames` lặp lại), đúng thứ tự chụp, ảnh gốc không lật gương.

    Không đủ dữ liệu (không thấy mặt, quá ít khung...): 422 `LIVENESS_INSUFFICIENT_DATA`,
    phiên giữ nguyên để thử lại. Không có chớp mắt: HTTP 200 kèm `result` FAIL (TC07).
    """
    blobs = await read_frames_limited(frames)

    def run() -> StepOutcome:
        return service.submit_liveness(session_id, decode_frames(blobs), vision)

    outcome = await run_in_threadpool(run)
    return LivenessStepResponse(session_id=session_id, status=outcome.status, result=outcome.result)