"""Embedding tổng hợp; không cần model, dataset hoặc ảnh mặt."""

import math

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("scipy")

from kiosk_ai.face.matcher import verify_match


@pytest.mark.parametrize("similarity,threshold", [(0.50004, 0.50002), (0.49998, 0.49999)])
def test_rounding_can_reverse_verification_near_threshold(similarity, threshold):
    a = np.zeros(512, dtype=np.float32)
    b = np.zeros(512, dtype=np.float32)
    a[0] = 1
    b[:2] = [similarity, math.sqrt(1 - similarity**2)]
    result = verify_match(a, b)
    assert result["status"] == "ok"
    score = result["similarity"]
    assert (score >= threshold) == (similarity >= threshold)
    assert (round(score, 4) >= threshold) != (score >= threshold)


def test_invalid_shape_and_zero_vector_are_errors():
    assert verify_match(np.ones(3), np.ones(512))["error_code"] == "INVALID_EMBEDDING_SHAPE"
    with np.errstate(invalid="ignore"):
        assert verify_match(np.zeros(512), np.ones(512))["status"] == "error"
