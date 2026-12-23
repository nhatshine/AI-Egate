"""Offline model path resolution; stdlib only, no embedding/runtime initialization."""
from __future__ import annotations

import importlib.metadata
import os
from pathlib import Path


def resolve_weights(model_home: Path | None = None) -> dict[str, Path]:
    """Cùng thứ tự chọn artifact với detector DeepFace; không tải file."""
    home = model_home or Path(os.environ.get("DEEPFACE_HOME", str(Path.home())))
    weights = home / ".deepface/weights"
    cv_root = Path(importlib.metadata.distribution("opencv-contrib-python").locate_file("cv2"))
    paths = {"arcface_weights.h5": weights / "arcface_weights.h5"}
    for name in ("haarcascade_frontalface_default.xml", "haarcascade_eye.xml"):
        packaged = cv_root / "data" / name
        paths[name] = packaged if packaged.is_file() else weights / name
    for name, path in paths.items():
        if not path.is_file() or path.is_symlink() or path.stat().st_size == 0:
            raise ValueError("Thiếu model offline hợp lệ; không tự tải weights")
    return paths


