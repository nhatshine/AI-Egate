"""Đọc ảnh tải lên thành mảng BGR (RAM, không lưu file). numpy/cv2 import lazy."""
from typing import Any

from app.core.enums import ErrorCode
from app.core.errors import AppError

MAX_IMAGE_BYTES = 5 * 1024 * 1024


def decode_image(data: bytes) -> Any:
    """Bytes JPEG/PNG -> ảnh BGR. Ảnh hỏng hoặc quá lớn: 422 INVALID_REQUEST."""
    if not data or len(data) > MAX_IMAGE_BYTES:
        raise AppError(ErrorCode.INVALID_REQUEST, "Ảnh gửi lên không hợp lệ", 422)
    try:
        import cv2
        import numpy as np
    except ImportError as exc:
        raise AppError(
            ErrorCode.INTERNAL_ERROR, "Môi trường chưa cài xử lý ảnh (numpy, opencv)", 503
        ) from exc
    image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise AppError(ErrorCode.INVALID_REQUEST, "Ảnh gửi lên không hợp lệ", 422)
    return image


MAX_FRAMES = 150
MAX_TOTAL_BYTES = 30 * 1024 * 1024


def decode_frames(blobs: list[bytes]) -> list[Any]:
    """Chuỗi ảnh (đúng thứ tự gửi) -> các ảnh BGR. Giới hạn số khung và tổng dung lượng."""
    if not blobs or len(blobs) > MAX_FRAMES or sum(len(b) for b in blobs) > MAX_TOTAL_BYTES:
        raise AppError(ErrorCode.INVALID_REQUEST, "Số khung hình hoặc dung lượng không hợp lệ", 422)
    return [decode_image(blob) for blob in blobs]


async def read_limited(
    upload: Any, max_bytes: int = MAX_IMAGE_BYTES, chunk_size: int = 64 * 1024
) -> bytes:
    """Đọc UploadFile theo khúc, dừng NGAY khi vượt max_bytes (không đọc hết rồi mới kiểm)."""
    data = bytearray()
    while chunk := await upload.read(chunk_size):
        data += chunk
        if len(data) > max_bytes:
            raise AppError(ErrorCode.INVALID_REQUEST, "Ảnh gửi lên quá lớn", 413)
    return bytes(data)


async def read_frames_limited(
    uploads: list[Any],
    max_frames: int = MAX_FRAMES,
    max_each: int = MAX_IMAGE_BYTES,
    max_total: int = MAX_TOTAL_BYTES,
) -> list[bytes]:
    """Đọc nhiều khung với giới hạn số khung, dung lượng mỗi khung và tổng, kiểm trong lúc đọc."""
    if not uploads or len(uploads) > max_frames:
        raise AppError(ErrorCode.INVALID_REQUEST, "Số khung hình không hợp lệ", 422)
    blobs: list[bytes] = []
    total = 0
    for upload in uploads:
        blob = await read_limited(upload, max_each)
        total += len(blob)
        if total > max_total:
            raise AppError(ErrorCode.INVALID_REQUEST, "Tổng dung lượng khung hình quá lớn", 413)
        blobs.append(blob)
    return blobs