"""Test quyết định liveness (không cần model, webcam hay numpy)."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

import pytest
from kiosk_ai.liveness.checker import LivenessConfig, check_liveness, evaluate_ear_series
from kiosk_ai.types import FrameSample, LivenessErrorCode, LivenessStatus

if TYPE_CHECKING:
    import numpy as np

CONFIG = LivenessConfig(
    ear_threshold=0.20, min_consecutive_frames=2, min_blinks=1, min_valid_frames=10
)


def _series(blink: bool) -> list[float]:
    open_eye = [0.30] * 10
    closed = [0.05] * 3 if blink else []
    return open_eye + closed + open_eye


def test_blink_passes() -> None:
    ears = _series(blink=True)
    result = evaluate_ear_series([1] * len(ears), ears, CONFIG)
    assert result.status is LivenessStatus.PASS
    assert result.error_code is LivenessErrorCode.NONE
    assert result.details["blinks"] == 1.0
    assert result.frames_used == len(ears)


def test_no_blink_fails() -> None:
    ears = _series(blink=False)
    result = evaluate_ear_series([1] * len(ears), ears, CONFIG)
    assert result.status is LivenessStatus.FAIL
    assert result.error_code is LivenessErrorCode.NO_LIVENESS_SIGNAL


def test_too_few_valid_frames() -> None:
    result = evaluate_ear_series([1] * 5, [0.3] * 5, CONFIG)
    assert result.status is LivenessStatus.INSUFFICIENT_DATA
    assert result.error_code is LivenessErrorCode.NOT_ENOUGH_FRAMES


def test_no_face() -> None:
    result = evaluate_ear_series([0] * 20, [None] * 20, CONFIG)
    assert result.status is LivenessStatus.INSUFFICIENT_DATA
    assert result.error_code is LivenessErrorCode.NO_FACE


def test_multiple_faces() -> None:
    result = evaluate_ear_series([2] * 20, [None] * 20, CONFIG)
    assert result.error_code is LivenessErrorCode.MULTIPLE_FACES


def test_length_mismatch_raises() -> None:
    with pytest.raises(ValueError, match="cùng độ dài"):
        evaluate_ear_series([1, 1], [0.3], CONFIG)


def test_config_requires_every_value() -> None:
    with pytest.raises(ValueError, match="Thiếu tham số"):
        LivenessConfig.from_dict({"ear_threshold": 0.2})
    with pytest.raises(ValueError, match="ear_threshold"):
        LivenessConfig(
            ear_threshold=1.5, min_consecutive_frames=2, min_blinks=1, min_valid_frames=5
        )


class _Image:
    shape = (4, 4, 3)


class _NoFace:
    def detect(self, frame_bgr: np.ndarray) -> list[np.ndarray]:
        return []


class _Broken:
    def detect(self, frame_bgr: np.ndarray) -> list[np.ndarray]:
        raise RuntimeError("model lỗi")


def _frames(count: int) -> list[FrameSample]:
    image = cast("np.ndarray", _Image())
    return [FrameSample(image=image, timestamp_ms=i * 33) for i in range(count)]


def test_check_liveness_no_face() -> None:
    result = check_liveness(_frames(20), _NoFace(), CONFIG)
    assert result.status is LivenessStatus.INSUFFICIENT_DATA
    assert result.error_code is LivenessErrorCode.NO_FACE
    assert result.processing_ms >= 0.0


def test_check_liveness_model_error() -> None:
    result = check_liveness(_frames(3), _Broken(), CONFIG)
    assert result.status is LivenessStatus.INSUFFICIENT_DATA
    assert result.error_code is LivenessErrorCode.MODEL_ERROR


def test_liveness_gap_breaks_blink() -> None:
    config = LivenessConfig(0.20, 2, 1, 3)
    cases = [
        ([1, 1, 0, 1, 1], [0.30, 0.10, None, 0.10, 0.30]),
        ([1, 1, 1, 1, 1], [0.30, 0.10, None, 0.10, 0.30]),
    ]
    for faces, ears in cases:
        result = evaluate_ear_series(faces, ears, config)
        assert result.status is LivenessStatus.FAIL
        assert result.details["blinks"] == 0.0
        assert result.frames_used == 4


def test_liveness_contiguous_blink_still_passes() -> None:
    config = LivenessConfig(0.20, 2, 1, 3)
    result = evaluate_ear_series(
        [1, 1, 1, 1],
        [0.30, 0.10, 0.10, 0.30],
        config,
    )
    assert result.status is LivenessStatus.PASS


@pytest.mark.parametrize("bad_ear", [float("nan"), float("inf"), -float("inf")])
def test_liveness_nonfinite_ear_breaks_sequence(bad_ear: float) -> None:
    config = LivenessConfig(0.20, 2, 1, 3)
    result = evaluate_ear_series(
        [1, 1, 1, 1, 1],
        [0.30, 0.10, bad_ear, 0.10, 0.30],
        config,
    )
    assert result.status is LivenessStatus.FAIL
    assert result.details["blinks"] == 0.0
    assert result.frames_used == 4


def test_liveness_nonfinite_ear_reduces_valid_frame_count() -> None:
    config = LivenessConfig(0.20, 2, 1, 4)
    result = evaluate_ear_series(
        [1, 1, 1, 1],
        [0.30, float("nan"), 0.10, 0.30],
        config,
    )
    assert result.status is LivenessStatus.INSUFFICIENT_DATA
    assert result.frames_used == 3
