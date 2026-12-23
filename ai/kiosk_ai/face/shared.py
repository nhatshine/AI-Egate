"""Một đường trích xuất cho enrollment, verification và benchmark."""

import numpy as np

from .embedder import get_face_embedding
from .enhance import enhance_face_image
from .provenance import runtime_contract, validate_vector


def extract_face_embedding(image_bgr: np.ndarray) -> np.ndarray:
    if (
        not isinstance(image_bgr, np.ndarray)
        or image_bgr.dtype != np.uint8
        or image_bgr.ndim != 3
        or image_bgr.shape[2] != 3
        or image_bgr.size == 0
    ):
        raise ValueError("Ảnh phải là BGR uint8 ba kênh")
    before = runtime_contract()
    result = validate_vector(get_face_embedding(enhance_face_image(image_bgr)))
    if runtime_contract() != before:
        raise ValueError("Runtime/model thay đổi trong lúc trích xuất")
    return result
