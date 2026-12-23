import os

import numpy as np

from .provenance import REPRESENT_OPTIONS, runtime_contract, validate_vector

_MODEL_INITIALIZED = False
_MODEL_CONTRACT = None


def warmup_face_model() -> None:
    """Nạp trước trọng số ArcFace vào bộ nhớ khi khởi động Kiosk (chạy offline)."""
    global _MODEL_INITIALIZED, _MODEL_CONTRACT
    contract = runtime_contract()
    if _MODEL_INITIALIZED and contract != _MODEL_CONTRACT:
        raise RuntimeError("Runtime/weights đã đổi; cần khởi động lại tiến trình")
    if not _MODEL_INITIALIZED:
        os.environ["DEEPFACE_BACKEND_ENGINE"] = "tensorflow"
        os.environ["TF_USE_LEGACY_KERAS"] = "1"
        # Lazy import: Chỉ load TensorFlow/DeepFace khi thực sự cần nạp model
        from deepface import DeepFace

        if DeepFace.backend_engine != "tensorflow":
            raise RuntimeError("DeepFace đã nạp engine khác; cần khởi động lại")
        DeepFace.build_model("ArcFace")
        _MODEL_CONTRACT = contract
        _MODEL_INITIALIZED = True


def get_face_embedding(image_array: np.ndarray) -> np.ndarray:
    """Trích xuất vector đặc trưng khuôn mặt 512 chiều bằng ArcFace.

    Raises:
        LookupError: "FACE_NOT_DETECTED" hoặc "MULTIPLE_FACES"
        RuntimeError: "MODEL_ERROR"
    """
    try:
        warmup_face_model()

        # Lazy import: Gọi DeepFace để inference
        from deepface import DeepFace
    except Exception as err:
        raise RuntimeError("MODEL_ERROR") from err
    try:
        results = DeepFace.represent(
            img_path=image_array,
            **REPRESENT_OPTIONS,
        )
    except Exception as err:
        # DeepFace 0.0.104 có exception chuyên biệt. ValueError chung của model
        # hoặc cấu hình không được coi là lỗi phát hiện mặt.
        try:
            from deepface.modules.exceptions import FaceNotDetected
        except ImportError as import_error:
            raise RuntimeError("MODEL_ERROR") from import_error
        if isinstance(err, FaceNotDetected):
            raise LookupError("FACE_NOT_DETECTED") from err  # noqa: TRY004 -- hợp đồng lỗi detector
        raise RuntimeError("MODEL_ERROR") from err

    if not isinstance(results, list) or any(not isinstance(row, dict) for row in results):
        raise RuntimeError("MODEL_ERROR")
    if not results:
        raise LookupError("FACE_NOT_DETECTED")
    if len(results) > 1:
        raise LookupError("MULTIPLE_FACES")

    try:
        embedding = np.asarray(results[0]["embedding"], dtype=np.float32)
        return validate_vector(embedding, require_float32=True)
    except Exception as err:
        raise RuntimeError("MODEL_ERROR") from err
