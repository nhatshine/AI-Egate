"""Nạp embedding khuôn mặt tham chiếu (.npy) cho backend. AI không tự đọc file (tránh Path Traversal).

face_ref là đường dẫn tương đối; sau khi chuẩn hóa BẮT BUỘC nằm trong thư mục data/.
Thông báo lỗi không kèm đường dẫn. Module Face import lazy (stub không nạp model hoặc tham chiếu thật).
Real mode trả ReferenceArtifact schema2, bắt buộc contract/receipt/manifest tin cậy.
Schema1 chỉ là legacy; không migrate hoặc chấp nhận cho verification.
"""
from pathlib import Path
from typing import Any

from app.core.enums import ErrorCode
from app.core.errors import AppError

REPO_ROOT = Path(__file__).resolve().parents[3]
DATA_DIR = REPO_ROOT / "data"


def _bad(message: str = "Thiếu dữ liệu khuôn mặt tham chiếu") -> AppError:
    return AppError(ErrorCode.INTERNAL_ERROR, message, 500)


def load_embedding(face_ref: str | None, data_dir: Path = DATA_DIR) -> Any:
    if not face_ref or not face_ref.endswith(".npy"):
        raise _bad()
    root = data_dir.resolve()
    path: Path | None = None
    for base in (REPO_ROOT, root):  # face_ref có thể ghi "data/faces/x.npy" hoặc "faces/x.npy"
        candidate = (base / face_ref).resolve()
        if candidate.is_file() and candidate.is_relative_to(root):
            path = candidate
            break
    if path is None:
        raise _bad()
    try:
        from kiosk_ai.face.provenance import read_reference, runtime_contract, validate_reference
    except ImportError as exc:
        raise AppError(ErrorCode.INTERNAL_ERROR, "Môi trường chưa cài module Face", 503) from exc
    try:
        artifact = read_reference(path)
        validate_reference(artifact, runtime_contract())
        return artifact
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise _bad("Không đọc được dữ liệu khuôn mặt tham chiếu") from exc
