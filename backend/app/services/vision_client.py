"""Cầu nối backend <-> module AI (kiosk_ai). Backend chỉ nói chuyện với AI qua đây.

- stub: AI giả, CHỈ cho dev (ngoài dev bị chặn, vì stub không xác thực gì).
- real: import kiosk_ai LAZY (backend 3.11 không cài AI vẫn chạy được ở chế độ stub).
  Cần PYTHONPATH trỏ tới thư mục ai/ và môi trường Python 3.12 đã cài AI.
Module AI chỉ trả điểm; PASS/FAIL do Rule Engine quyết định (Điều 14.6).
"""
import importlib
import json
import math
import threading
from collections.abc import Callable, Sequence
from copy import deepcopy
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Protocol

from app.core.config import get_settings
from app.core.enums import ErrorCode
from app.core.errors import AppError

# backend/app/services/vision_client.py -> parents[3] là thư mục gốc repo
DEFAULT_THRESHOLDS = Path(__file__).resolve().parents[3] / "ai" / "kiosk_ai" / "thresholds.json"

# Timestamp CHỈ là số thứ tự giả (i * 33 ms), KHÔNG phải thời gian chụp thật. Checker hiện đếm
# chớp theo thứ tự khung nên không ảnh hưởng, nhưng không được dùng để đo thời lượng chớp
# hay latency. Nếu sau này cần, frontend phải gửi thời điểm chụp thật.
FRAME_INTERVAL_MS = 33


class VisionClient(Protocol):
    def decode_qr_text(self, image: Any) -> str:
        """Ảnh BGR -> chuỗi QR thô. Không đọc được: AppError QR_UNREADABLE (422)."""
        ...

    def face_similarity(self, live_image: Any, reference_embedding: Any) -> float:
        """Điểm cosine (cao = giống). Lỗi chụp/mô hình: AppError."""
        ...

    def face_threshold(self) -> float:
        """Ngưỡng so khớp đã hiệu chuẩn. Chưa có: AppError 503."""
        ...

    def liveness_passed(self, frames: Sequence[Any]) -> bool:
        """Chuỗi khung BGR (không lật gương, đúng thứ tự). True=đạt, False=FAIL nghiệp vụ.
        Thiếu dữ liệu: AppError 422; chưa hiệu chuẩn: 503."""
        ...

    def warmup(self) -> None: ...

    def close(self) -> None: ...


def _not_calibrated() -> AppError:
    return AppError(ErrorCode.INTERNAL_ERROR, "Hệ thống chưa hiệu chuẩn ngưỡng", 503)


def _read_section(path: Path, section: str) -> dict:
    """Đọc một mục của thresholds.json; thiếu hoặc sai kiểu thì từ chối (fail-closed)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))[section]
    except (OSError, ValueError, KeyError, TypeError):
        raise _not_calibrated() from None
    if not isinstance(data, dict):
        raise _not_calibrated()
    return data


def load_face_threshold(path: Path) -> float:
    """Đọc ngưỡng khuôn mặt; thiếu, null hoặc sai kiểu thì từ chối (fail-closed)."""
    value = _read_section(path, "face_verification").get("threshold")
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(value)
        or not -1.0 <= value <= 1.0
    ):
        raise _not_calibrated()
    return float(value)


def _import_pipeline(module_name: str = "kiosk_ai.pipeline") -> Any:
    try:
        return importlib.import_module(module_name)
    except ImportError as exc:
        raise AppError(
            ErrorCode.INTERNAL_ERROR, "Module AI chưa được cài trong môi trường này", 503
        ) from exc


def _load_liveness_config(data: dict) -> Any:
    """Validate bằng lớp AI, không nạp extractor hoặc model."""
    checker = _import_pipeline("kiosk_ai.liveness.checker")
    return checker.LivenessConfig.from_dict(data)


def _preflight_model_assets() -> Any:
    """Xác minh cùng contract/manifest như verification, trước mọi model factory."""
    return _import_pipeline("kiosk_ai.face.provenance").runtime_contract()


def _load_liveness_kit() -> Any:
    """Nạp extractor (tốn thời gian, chỉ làm một lần) và các lớp của kiosk_ai."""
    checker = _import_pipeline("kiosk_ai.liveness.checker")
    types = _import_pipeline("kiosk_ai.types")
    landmarks = _import_pipeline("kiosk_ai.liveness.landmarks")
    return SimpleNamespace(
        extractor=landmarks.FaceLandmarkExtractor(),
        check_liveness=checker.check_liveness,
        FrameSample=types.FrameSample,
    )


class RealVisionClient:
    def __init__(
        self,
        thresholds_path: Path = DEFAULT_THRESHOLDS,
        ai_loader: Callable[[], Any] = _import_pipeline,
        kit_loader: Callable[[], Any] = _load_liveness_kit,
        warmup_fn: Callable[[], Any] | None = None,
        *,
        config_loader: Callable[[dict], Any] = _load_liveness_config,
        model_preflight: Callable[[], Any] = _preflight_model_assets,
    ) -> None:
        self._thresholds_path = thresholds_path
        self._ai_loader = ai_loader
        self._kit_loader = kit_loader
        self._warmup_fn = warmup_fn
        self._config_loader = config_loader
        self._model_preflight = model_preflight
        self._ai: Any = None
        self._kit: Any = None
        self._kit_contract: Any = None
        # Extractor chưa kiểm chứng an toàn luồng (Nam): mọi lần dùng đi qua khóa này.
        self._lock = threading.Lock()

    def _pipeline(self) -> Any:
        if self._ai is None:
            self._ai = self._ai_loader()
        return self._ai

    def _liveness_kit(self, contract: Any) -> Any:  # gọi khi đang giữ self._lock
        if self._kit is None:
            bound_contract = deepcopy(contract)
            try:
                self._kit = self._kit_loader()
            except FileNotFoundError as exc:
                raise AppError(
                    ErrorCode.INTERNAL_ERROR,
                    "Thiếu file model landmark (models/face_landmarker.task)",
                    503,
                ) from exc
            self._kit_contract = bound_contract
        elif contract != self._kit_contract:
            raise AppError(ErrorCode.INTERNAL_ERROR, "Runtime/model đã thay đổi", 503)
        return self._kit

    def decode_qr_text(self, image: Any) -> str:
        try:
            return self._pipeline().decode_qr_text(image)
        except LookupError as exc:  # AI ném LookupError("QR_UNREADABLE")
            raise AppError(
                ErrorCode.QR_UNREADABLE, "Không đọc được mã QR, hãy quét lại", 422
            ) from exc

    def face_similarity(self, live_image: Any, reference_embedding: Any) -> float:
        with self._lock:
            out = self._pipeline().verify_face_pipeline(live_image, reference_embedding)
        if out.get("status") == "ok":
            score = out.get("similarity")
            if isinstance(score, int | float) and math.isfinite(score):
                return float(score)
            raise AppError(ErrorCode.INTERNAL_ERROR, "Điểm khuôn mặt không hợp lệ", 500)
        code = out.get("error_code")
        if code == "FACE_NOT_DETECTED":
            raise AppError(ErrorCode.FACE_NOT_DETECTED, "Không thấy khuôn mặt, hãy chụp lại", 422)
        if code == "MULTIPLE_FACES":
            raise AppError(ErrorCode.MULTIPLE_FACES, "Có nhiều khuôn mặt trong khung hình", 422)
        # MODEL_ERROR, INVALID_EMBEDDING_SHAPE...: lỗi hệ thống, KHÔNG phải kết quả FAIL.
        raise AppError(ErrorCode.INTERNAL_ERROR, "Lỗi xử lý khuôn mặt", 500)

    def face_threshold(self) -> float:
        return load_face_threshold(self._thresholds_path)

    def _liveness_config(self) -> Any:
        data = _read_section(self._thresholds_path, "liveness")
        try:
            return self._config_loader(data)
        except (ValueError, TypeError, OverflowError):
            raise _not_calibrated() from None

    def liveness_passed(self, frames: Sequence[Any]) -> bool:
        with self._lock:
            config = self._liveness_config()
            before = deepcopy(self._readiness_contract())
            kit = self._liveness_kit(before)
            samples = [
                kit.FrameSample(image=image, timestamp_ms=i * FRAME_INTERVAL_MS)
                for i, image in enumerate(frames)
            ]
            result = kit.check_liveness(samples, kit.extractor, config)
            if self._readiness_contract() != before:
                raise AppError(ErrorCode.INTERNAL_ERROR, "Runtime/model đã thay đổi", 503)
        status = result.status.value
        if status == "pass":
            return True
        if status == "fail":
            return False
        if result.error_code.value == "model_error":
            raise AppError(ErrorCode.INTERNAL_ERROR, "Lỗi xử lý liveness", 500)
        raise AppError(
            ErrorCode.LIVENESS_INSUFFICIENT_DATA,
            "Chưa đủ dữ liệu để kiểm tra, hãy thử lại",
            422,
        )

    def _readiness_contract(self) -> Any:
        try:
            return self._model_preflight()
        except (OSError, ValueError) as exc:
            raise AppError(
                ErrorCode.INTERNAL_ERROR, "Thiếu hoặc không hợp lệ model offline", 503
            ) from exc

    def warmup(self) -> None:
        """Fail-closed readiness trước khi nạp mô hình khuôn mặt lúc khởi động."""
        self.face_threshold()
        self._liveness_config()
        self._readiness_contract()
        fn = self._warmup_fn or _import_pipeline("kiosk_ai.face.embedder").warmup_face_model
        fn()

    def close(self) -> None:
        with self._lock:
            if self._kit is not None:
                self._kit.extractor.close()
                self._kit = None
            self._kit_contract = None


@dataclass
class StubVisionClient:
    """AI giả có kiểm soát, để test luồng 8 bước khi chưa có AI thật."""

    qr_text: str | None = None
    similarity: float = 0.95
    threshold: float = 0.5
    liveness: bool = True

    def decode_qr_text(self, image: Any) -> str:
        if self.qr_text is None:
            raise AppError(ErrorCode.QR_UNREADABLE, "Không đọc được mã QR, hãy quét lại", 422)
        return self.qr_text

    def face_similarity(self, live_image: Any, reference_embedding: Any) -> float:
        return self.similarity

    def face_threshold(self) -> float:
        return self.threshold

    def liveness_passed(self, frames: Sequence[Any]) -> bool:
        return self.liveness

    def warmup(self) -> None:
        return None

    def close(self) -> None:
        return None


@lru_cache
def get_vision_client() -> VisionClient:
    settings = get_settings()
    if settings.vision_mode == "real":
        path = Path(settings.thresholds_path) if settings.thresholds_path else DEFAULT_THRESHOLDS
        return RealVisionClient(thresholds_path=path)
    if settings.app_env != "dev":
        raise AppError(ErrorCode.INTERNAL_ERROR, "Chế độ stub chỉ được dùng ở môi trường dev", 503)
    return StubVisionClient()


def close_vision_client() -> None:
    """Đóng tài nguyên (extractor) khi tắt app. Không tạo client mới nếu chưa có."""
    if get_vision_client.cache_info().currsize:
        get_vision_client().close()
