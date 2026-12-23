"""Bước 6 và 7: nhận ảnh chụp mặt, so với ảnh tham chiếu, Rule Engine quyết định PASS/FAIL."""
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, UploadFile
from starlette.concurrency import run_in_threadpool

from app.api.deps import get_embedding_loader, get_verification_service, get_vision
from app.schemas.face import FaceStepResponse
from app.services.image_input import decode_image, read_limited
from app.services.verification_service import StepOutcome, VerificationService
from app.services.vision_client import VisionClient

router = APIRouter(prefix="/sessions", tags=["face"])


@router.post("/{session_id}/face", response_model=FaceStepResponse)
async def submit_face(
    session_id: str,
    service: Annotated[VerificationService, Depends(get_verification_service)],
    vision: Annotated[VisionClient, Depends(get_vision)],
    load_embedding: Annotated[Callable[[str | None], Any], Depends(get_embedding_loader)],
    image: Annotated[UploadFile, File()],
):
    """Bước 6 và 7: một ảnh chụp mặt (BGR, không lật gương). Phản hồi luôn kèm `result`.

    Không thấy mặt hoặc nhiều mặt: 422, phiên giữ nguyên để chụp lại.
    Khuôn mặt không khớp: HTTP 200 kèm FAIL `FACE_MISMATCH` (TC05).
    """
    data = await read_limited(image)

    def run() -> StepOutcome:
        return service.submit_face(session_id, decode_image(data), vision, load_embedding)

    outcome = await run_in_threadpool(run)
    assert outcome.result is not None
    return FaceStepResponse(session_id=session_id, status=outcome.status, result=outcome.result)