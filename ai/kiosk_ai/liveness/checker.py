"""Quyết định liveness bằng chớp mắt (EAR) cho một chuỗi khung hình.

Khung hình: ảnh BGR uint8 gốc từ camera, KHÔNG lật gương (xem ADR 0007).
Ngưỡng không có giá trị mặc định: phải truyền vào từ thresholds.json sau khi
đo thực nghiệm (hợp đồng khoản 14.6).
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, fields
from statistics import mean, median
from typing import TYPE_CHECKING, Protocol, Self

from ..types import LivenessErrorCode, LivenessResult, LivenessStatus
from .blink_ear import count_blinks, ear_from_landmarks

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    import numpy as np

    from ..types import FrameSample

# 6 điểm mốc mỗi mắt theo thứ tự p1..p6 của EAR (Face Landmarker, 478 điểm).
# Hai mắt khớp với cột ear_eye_33 và ear_eye_362 trong dữ liệu đã thu.
DEFAULT_EYE_INDICES: tuple[tuple[int, ...], ...] = (
    (33, 160, 158, 133, 153, 144),
    (362, 385, 387, 263, 373, 380),
)


class LandmarkSource(Protocol):
    """Nguồn landmark, ví dụ FaceLandmarkExtractor."""

    def detect(self, frame_bgr: np.ndarray) -> list[np.ndarray]: ...


@dataclass(frozen=True)
class LivenessConfig:
    """Tham số quyết định. Mọi giá trị bắt buộc, không có mặc định."""

    ear_threshold: float
    min_consecutive_frames: int
    min_blinks: int
    min_valid_frames: int

    def __post_init__(self) -> None:
        if not 0.0 < self.ear_threshold < 1.0:
            raise ValueError("ear_threshold phải nằm trong (0, 1)")
        if self.min_consecutive_frames < 1:
            raise ValueError("min_consecutive_frames phải >= 1")
        if self.min_blinks < 1:
            raise ValueError("min_blinks phải >= 1")
        if self.min_valid_frames < 1:
            raise ValueError("min_valid_frames phải >= 1")

    @classmethod
    def from_dict(cls, data: Mapping[str, float]) -> Self:
        names = [f.name for f in fields(cls)]
        missing = [n for n in names if n not in data]
        if missing:
            raise ValueError(f"Thiếu tham số liveness: {', '.join(missing)}")
        return cls(
            ear_threshold=float(data["ear_threshold"]),
            min_consecutive_frames=int(data["min_consecutive_frames"]),
            min_blinks=int(data["min_blinks"]),
            min_valid_frames=int(data["min_valid_frames"]),
        )


def _insufficient_code(n_faces: Sequence[int]) -> LivenessErrorCode:
    total = len(n_faces)
    zero = sum(1 for n in n_faces if n == 0)
    multi = sum(1 for n in n_faces if n >= 2)
    if multi and multi >= zero:
        return LivenessErrorCode.MULTIPLE_FACES
    if zero and zero * 2 >= total:
        return LivenessErrorCode.NO_FACE
    return LivenessErrorCode.NOT_ENOUGH_FRAMES


def evaluate_ear_series(
    n_faces: Sequence[int],
    ears: Sequence[float | None],
    config: LivenessConfig,
    processing_ms: float = 0.0,
) -> LivenessResult:
    """Quyết định từ số mặt và EAR của từng khung (EAR là None khi không có đúng 1 mặt)."""
    if len(n_faces) != len(ears):
        raise ValueError("n_faces và ears phải cùng độ dài")
    valid: list[float] = []
    segments: list[list[float]] = []
    segment: list[float] = []
    for n, ear in zip(n_faces, ears, strict=True):
        if n != 1 or ear is None or not math.isfinite(ear):
            if segment:
                segments.append(segment)
                segment = []
            continue
        valid.append(ear)
        segment.append(ear)
    if segment:
        segments.append(segment)
    details = {"frames_total": float(len(n_faces))}
    if len(valid) < config.min_valid_frames:
        return LivenessResult(
            status=LivenessStatus.INSUFFICIENT_DATA,
            error_code=_insufficient_code(n_faces),
            details=details,
            processing_ms=processing_ms,
            frames_used=len(valid),
        )
    blinks = sum(
        count_blinks(part, config.ear_threshold, config.min_consecutive_frames)
        for part in segments
    )
    details |= {
        "blinks": float(blinks),
        "ear_min": float(min(valid)),
        "ear_median": float(median(valid)),
        "ear_max": float(max(valid)),
    }
    passed = blinks >= config.min_blinks
    return LivenessResult(
        status=LivenessStatus.PASS if passed else LivenessStatus.FAIL,
        error_code=LivenessErrorCode.NONE if passed else LivenessErrorCode.NO_LIVENESS_SIGNAL,
        score=float(blinks),
        details=details,
        processing_ms=processing_ms,
        frames_used=len(valid),
    )


def check_liveness(
    frames: Sequence[FrameSample],
    extractor: LandmarkSource,
    config: LivenessConfig,
    eye_indices: Sequence[Sequence[int]] = DEFAULT_EYE_INDICES,
) -> LivenessResult:
    """Chạy extractor trên từng khung, tính EAR trung bình hai mắt rồi quyết định."""
    start = time.perf_counter()
    n_faces: list[int] = []
    ears: list[float | None] = []
    try:
        for frame in frames:
            faces = extractor.detect(frame.image)
            n_faces.append(len(faces))
            if len(faces) == 1:
                height, width = frame.image.shape[:2]
                ears.append(
                    mean(ear_from_landmarks(faces[0], idx, width, height) for idx in eye_indices)
                )
            else:
                ears.append(None)
    except (RuntimeError, ValueError, OSError):
        return LivenessResult(
            status=LivenessStatus.INSUFFICIENT_DATA,
            error_code=LivenessErrorCode.MODEL_ERROR,
            processing_ms=(time.perf_counter() - start) * 1000.0,
        )
    elapsed_ms = (time.perf_counter() - start) * 1000.0
    return evaluate_ear_series(n_faces, ears, config, processing_ms=elapsed_ms)
