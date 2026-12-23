import math

import pytest
from app.core.enums import FailCode
from app.services.rule_engine import check_face

THRESHOLD = 0.5


@pytest.mark.parametrize("score", [None, math.nan, math.inf, -math.inf, 1.5, -1.5])
def test_invalid_face_score_is_mismatch(score):
    assert check_face(score, THRESHOLD) is FailCode.FACE_MISMATCH


def test_score_below_threshold_is_mismatch():
    assert check_face(0.3, THRESHOLD) is FailCode.FACE_MISMATCH


def test_score_equal_to_threshold_passes():
    assert check_face(0.5, THRESHOLD) is None


def test_score_above_threshold_passes():
    assert check_face(0.9, THRESHOLD) is None