"""Enrollment schema2: cần configured/pinned runtime receipt và approved model manifest.

Chỉ lưu embedding/provenance, không sao chép ảnh nguồn; không tự migrate schema1.
"""

import argparse
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "ai"))


def enroll(image: Path, output: Path, model_home: Path) -> None:
    import os

    import cv2
    from kiosk_ai.face.provenance import runtime_contract, save_reference, sidecar
    from kiosk_ai.face.shared import extract_face_embedding

    image = image.resolve()
    output = output.absolute()
    # Chặn thư mục riêng của Liveness và mọi artifact trong Git chưa được ignore.
    from subprocess import run

    liveness = REPO / "ai/experiments/results/liveness"
    resolved = output.resolve()
    if resolved == liveness or liveness in resolved.parents:
        raise ValueError("Không dùng thư mục Liveness")
    if REPO == resolved or REPO in resolved.parents:
        for path in (resolved, sidecar(resolved)):
            if run(["git", "check-ignore", "-q", str(path)], cwd=REPO, check=False).returncode:
                raise ValueError("Đầu ra trong repository phải được Git bỏ qua")
    if output.suffix != ".npy" or not output.parent.is_dir():
        raise ValueError("Đầu ra .npy cần thư mục có sẵn do người dùng quản lý")
    if (
        output.exists()
        or output.is_symlink()
        or sidecar(output).exists()
        or sidecar(output).is_symlink()
    ):
        raise FileExistsError("Embedding hoặc metadata đã tồn tại")
    os.environ["DEEPFACE_HOME"] = str(model_home.resolve())
    contract = runtime_contract()  # dừng trước decode/inference nếu thiếu model offline
    frame = cv2.imread(str(image), cv2.IMREAD_COLOR)
    if frame is None:
        raise ValueError("Không decode được ảnh enrollment")
    vector = extract_face_embedding(frame)
    if runtime_contract() != contract:
        raise ValueError("Runtime/model thay đổi trong lúc enrollment")
    save_reference(output, vector, contract)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model-home", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        enroll(args.image, args.output, args.model_home)
    except Exception:  # noqa: BLE001
        # Không in đường dẫn ảnh, danh tính hoặc dữ liệu sinh trắc học.
        print(
            "Enrollment không hoàn tất; kiểm tra đầu vào, model offline và artifact tồn tại.",
            file=sys.stderr,
        )
        return 1
    print("Đã tạo embedding và metadata mới; checksum không xác thực danh tính người tạo.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
