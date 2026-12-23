"""Thu chuỗi EAR theo thời gian cho thực nghiệm liveness. Chỉ ghi số, không ghi ảnh.

Mỗi lần chạy cần --output-dir mới ngoài Git, ghi CSV frame, capture metadata
(frontend-like), runs.csv một dòng và collection_receipt.json khi hoàn tất.
Không append registry cũ. --dry-run chỉ kiểm tra, không tạo file hoặc mở camera.

Ví dụ (chạy từ thư mục gốc repo, sau khi `pip install -e ./ai --no-deps`):
    python ai/experiments/eval_liveness.py --participant P01 --scenario live_blink \
        --distance-cm 50 --frontend-like --output-dir /duong-dan-rieng/lan-thu-moi --dry-run
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import statistics
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

from kiosk_ai.liveness.blink_ear import EYE_INDICES, ear_from_landmarks
from kiosk_ai.liveness.landmarks import DEFAULT_MODEL_PATH, FaceLandmarkExtractor

SCENARIOS = {
    "live_natural": "Nhìn thẳng vào camera, giữ tự nhiên",
    "live_blink": "Nhìn thẳng, chớp mắt chủ động vài lần, mỗi lần một nhịp",
    "eyes_closed": "Nhắm mắt trong suốt thời gian đo",
    "spoof_print": "Đưa ảnh in trước camera",
    "spoof_screen": "Đưa màn hình đang hiển thị ảnh trước camera",
    "no_face": "Che camera hoặc đứng ngoài khung hình",
}
LIGHTING = ("normal", "dim", "backlit")
PARTICIPANT_RE = re.compile(r"P\d{2,3}")
SCRIPT_DIR = Path(__file__).resolve().parent
RESULTS_DIR = SCRIPT_DIR / "results" / "liveness"
REPO_ROOT = SCRIPT_DIR.parents[1]
FRAME_COLUMNS = ["t_ms", "n_faces", "ear_eye_33", "ear_eye_362", "detect_ms"]
RUN_COLUMNS = [
    "run_id",
    "participant",
    "scenario",
    "lighting",
    "distance_cm",
    "camera",
    "width",
    "height",
    "duration_s",
    "frames",
    "frames_one_face",
    "started_utc",
    "model_sha256",
    "git_commit",
]


def validate_participant(code: str) -> str:
    """Chỉ nhận mã dạng P01, P02, ... để không ghi tên thật vào dữ liệu."""
    if not PARTICIPANT_RE.fullmatch(code):
        raise ValueError("Mã người tham gia phải có dạng P01, P02, ... (không ghi tên thật)")
    return code


def build_run_id(participant: str, scenario: str, started: datetime) -> str:
    return f"{participant}_{scenario}_{started:%Y%m%dT%H%M%SZ}"


def summarize(rows: list[dict]) -> dict:
    """Số khung, và min, median, max của EAR (chỉ tính khung có đúng 1 khuôn mặt)."""
    valid = [row for row in rows if row["n_faces"] == 1]
    summary: dict = {"frames": len(rows), "frames_one_face": len(valid)}
    for key in ("ear_eye_33", "ear_eye_362"):
        values = [row[key] for row in valid if row[key] is not None]
        if values:
            summary[key] = {
                "min": min(values),
                "median": statistics.median(values),
                "max": max(values),
            }
    return summary


def is_git_ignored(path: Path) -> bool | None:
    """True nếu git bỏ qua path, False nếu không, None nếu không kiểm tra được."""
    try:
        result = subprocess.run(
            ["git", "check-ignore", "-q", str(path)],
            cwd=SCRIPT_DIR,
            capture_output=True,
            check=False,
        )
    except OSError:
        return None
    if result.returncode == 0:
        return True
    if result.returncode == 1:
        return False
    return None


def git_commit() -> str:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=SCRIPT_DIR,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return ""
    return result.stdout.strip() if result.returncode == 0 else ""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def record(
    camera_index: int, duration_s: float, width: int, height: int, model_path: Path
) -> tuple[list[dict], tuple[int, int]]:
    """Ghi chuỗi EAR từ camera. Khung hình chỉ nằm trong bộ nhớ, không ghi ra đĩa."""
    import cv2

    cap = cv2.VideoCapture(camera_index)
    if not cap.isOpened():
        raise RuntimeError(f"Không mở được camera {camera_index}")
    if width:
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
    if height:
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
    rows: list[dict] = []
    frame_size = (0, 0)
    try:
        with FaceLandmarkExtractor(model_path) as extractor:
            for _ in range(10):  # bỏ vài khung đầu vì camera đang tự chỉnh sáng
                cap.read()
            start = time.perf_counter()
            while time.perf_counter() - start < duration_s:
                ok, frame = cap.read()
                if not ok:
                    continue
                t_ms = (time.perf_counter() - start) * 1000
                frame_height, frame_width = frame.shape[:2]
                frame_size = (frame_width, frame_height)
                detect_start = time.perf_counter()
                faces = extractor.detect(frame)
                detect_ms = (time.perf_counter() - detect_start) * 1000
                row = {
                    "t_ms": round(t_ms, 1),
                    "n_faces": len(faces),
                    "ear_eye_33": None,
                    "ear_eye_362": None,
                    "detect_ms": round(detect_ms, 1),
                }
                if len(faces) == 1:
                    for column, key in (("ear_eye_33", "eye_33"), ("ear_eye_362", "eye_362")):
                        ear = ear_from_landmarks(
                            faces[0], EYE_INDICES[key], frame_width, frame_height
                        )
                        row[column] = round(ear, 4)
                rows.append(row)
    finally:
        cap.release()
    return rows, frame_size


def encode_frontend_jpeg(frame, cv2) -> tuple[bytes, tuple[int, int]]:
    """Gioi han 640x480, giu ty le, khong phong lon; JPEG quality 80."""
    height, width = frame.shape[:2]
    scale = min(640 / width, 480 / height, 1.0)
    out_width = max(1, round(width * scale))
    out_height = max(1, round(height * scale))
    if scale < 1.0:
        frame = cv2.resize(
            frame,
            (out_width, out_height),
            interpolation=cv2.INTER_AREA,
        )
    ok, encoded = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
    if not ok:
        raise RuntimeError("Khong ma hoa duoc JPEG")
    return encoded.tobytes(), (out_width, out_height)


def record_frontend_like(
    camera_index: int,
    duration_s: float,
    width: int,
    height: int,
    model_path: Path,
) -> tuple[list[dict], tuple[int, int], dict]:
    """Thu JPEG trong RAM truoc, sau do giai ma va trich EAR."""
    import cv2
    import numpy as np

    max_frames = 150
    max_each_bytes = 5 * 1024 * 1024
    max_total_bytes = 30 * 1024 * 1024

    cap = cv2.VideoCapture(camera_index)
    if not cap.isOpened():
        raise RuntimeError(f"Khong mo duoc camera {camera_index}")

    packets: list[tuple[float, bytes]] = []
    source_sizes: set[tuple[int, int]] = set()
    output_sizes: set[tuple[int, int]] = set()
    total_bytes = 0

    try:
        cap.set(
            cv2.CAP_PROP_FOURCC,
            cv2.VideoWriter_fourcc(*"MJPG"),
        )
        if width:
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        if height:
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        cap.set(cv2.CAP_PROP_FPS, 30)

        for _ in range(10):
            cap.read()

        start = time.perf_counter()
        while time.perf_counter() - start < duration_s and len(packets) < max_frames:
            ok, frame = cap.read()
            if not ok:
                continue

            t_ms = (time.perf_counter() - start) * 1000
            fh, fw = frame.shape[:2]
            source_sizes.add((fw, fh))

            blob, output_size = encode_frontend_jpeg(frame, cv2)
            if len(blob) > max_each_bytes:
                raise RuntimeError("Mot JPEG vuot 5 MiB")
            total_bytes += len(blob)
            if total_bytes > max_total_bytes:
                raise RuntimeError("Tong JPEG vuot 30 MiB")

            output_sizes.add(output_size)
            packets.append((t_ms, blob))

        capture_s = time.perf_counter() - start
    finally:
        cap.release()

    if not packets:
        return [], (0, 0), {}

    if len(output_sizes) != 1:
        raise RuntimeError("Kich thuoc anh thay doi trong mot luot thu")

    frame_size = next(iter(output_sizes))
    rows: list[dict] = []

    with FaceLandmarkExtractor(model_path) as extractor:
        for t_ms, blob in packets:
            frame = cv2.imdecode(
                np.frombuffer(blob, dtype=np.uint8),
                cv2.IMREAD_COLOR,
            )
            if frame is None:
                raise RuntimeError("Khong giai ma duoc JPEG")

            frame_height, frame_width = frame.shape[:2]
            detect_start = time.perf_counter()
            faces = extractor.detect(frame)
            detect_ms = (time.perf_counter() - detect_start) * 1000

            row = {
                "t_ms": round(t_ms, 1),
                "n_faces": len(faces),
                "ear_eye_33": None,
                "ear_eye_362": None,
                "detect_ms": round(detect_ms, 1),
            }
            if len(faces) == 1:
                for column, key in (
                    ("ear_eye_33", "eye_33"),
                    ("ear_eye_362", "eye_362"),
                ):
                    ear = ear_from_landmarks(
                        faces[0],
                        EYE_INDICES[key],
                        frame_width,
                        frame_height,
                    )
                    row[column] = round(ear, 4)
            rows.append(row)

    metadata = {
        "mode": "frontend_like",
        "capture_duration_s": round(capture_s, 3),
        "capture_fps": round(len(packets) / capture_s, 2),
        "source_resolutions": sorted([list(size) for size in source_sizes]),
        "output_resolution": list(frame_size),
        "jpeg_quality": 80,
        "jpeg_frames": len(packets),
        "total_jpeg_bytes": total_bytes,
        "timestamps": "measured_at_capture",
    }
    return rows, frame_size, metadata


def private_new_file(path: Path):
    """Không ghi đè kể cả symlink hoặc file xuất hiện sau preflight."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    return os.fdopen(os.open(path, flags, 0o600), "w", newline="", encoding="utf-8")


def git_directory(path: Path) -> bool:
    return (path / ".git").exists()


def preflight_output(path: Path, run_id: str) -> Path:
    """Chỉ đọc. Một directory mới cho mỗi run; không chạm registry lịch sử."""
    path = path.absolute()
    if any(part.is_symlink() for part in (path, *path.parents)):
        raise ValueError("Không dùng output qua symlink")
    target = path.resolve()
    history = RESULTS_DIR.resolve()
    if target == history or history in target.parents or target in history.parents:
        raise ValueError("Không ghi vào hoặc bao quanh dữ liệu lịch sử")
    if target == REPO_ROOT or REPO_ROOT in target.parents:
        raise ValueError("Output phải nằm ngoài repository, kể cả thư mục bị ignore")
    if any(git_directory(parent) for parent in (target, *target.parents)):
        raise ValueError("Output không được nằm trong Git repository khác")
    if target.exists():
        raise FileExistsError("Output đã tồn tại; không append hoặc ghi đè")
    if not target.parent.is_dir() or not os.access(target.parent, os.W_OK):
        raise ValueError("Output cần parent có sẵn và có quyền ghi")
    for suffix in (".csv", ".capture.json"):
        if (history / (run_id + suffix)).exists():
            raise FileExistsError("Run ID trùng bằng chứng lịch sử")
    registry = history / "runs.csv"
    if registry.exists():
        with registry.open(newline="", encoding="utf-8") as stream:
            if any(row.get("run_id") == run_id for row in csv.DictReader(stream)):
                raise FileExistsError("Run ID đã có trong registry lịch sử")
    return target


def write_frames(path: Path, rows: list[dict]) -> None:
    with private_new_file(path) as handle:
        writer = csv.DictWriter(handle, fieldnames=FRAME_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


def write_run(path: Path, row: dict) -> None:
    with private_new_file(path) as handle:
        writer = csv.DictWriter(handle, fieldnames=RUN_COLUMNS)
        writer.writeheader()
        writer.writerow(row)


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Thu chuỗi EAR cho thực nghiệm liveness (chỉ ghi số, không ghi ảnh)"
    )
    parser.add_argument("--participant", required=True, help="Mã người tham gia, ví dụ P01")
    parser.add_argument("--scenario", required=True, choices=list(SCENARIOS))
    parser.add_argument("--lighting", choices=LIGHTING, default="normal")
    parser.add_argument(
        "--distance-cm", type=int, required=True, help="Khoảng cách mặt đến camera, cm"
    )
    parser.add_argument("--duration-s", type=float, default=10.0)
    parser.add_argument("--camera", type=int, default=0)
    parser.add_argument("--width", type=int, default=0)
    parser.add_argument("--height", type=int, default=0)
    parser.add_argument("--countdown-s", type=int, default=3)
    parser.add_argument("--model", type=Path, default=None)
    parser.add_argument(
        "--output-dir",
        type=Path,
        required=True,
        help="Directory chưa tồn tại, ngoài Git; mỗi run dùng directory riêng",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preflight chỉ đọc, không tạo directory hoặc mở camera",
    )
    parser.add_argument(
        "--frontend-like",
        action="store_true",
        required=True,
        help="Bắt buộc: giao thức JPEG/metadata tương thích audit hiện tại",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        participant = validate_participant(args.participant)
    except ValueError as error:
        print(f"Lỗi: {error}", file=sys.stderr)
        return 2
    if not 10 <= args.distance_cm <= 200:
        print("Lỗi: --distance-cm phải trong khoảng 10 đến 200", file=sys.stderr)
        return 2
    if not 1 <= args.duration_s <= 120:
        print("Lỗi: --duration-s phải trong khoảng 1 đến 120", file=sys.stderr)
        return 2
    model_path = args.model or DEFAULT_MODEL_PATH
    if not model_path.is_file():
        print(f"Lỗi: không thấy model {model_path}", file=sys.stderr)
        return 2

    started = datetime.now(UTC)
    # UUID giữ ID riêng giữa các thư mục/buổi thu; audit chấp nhận ký tự underscore.
    run_id = build_run_id(participant, args.scenario, started) + "_" + uuid.uuid4().hex
    try:
        output = preflight_output(args.output_dir, run_id)
        model_sha256 = sha256_file(model_path)
    except (OSError, ValueError):
        print("Preflight không đạt: kiểm tra output mới ngoài Git và xung đột ID.", file=sys.stderr)
        return 3
    if args.dry_run:
        print(
            json.dumps(
                {
                    "preflight": "ok",
                    "output_dir": str(output),
                    "candidate_run_id": run_id,
                    "model_sha256": model_sha256,
                    "note": "Chỉ kiểm tra; chưa giữ chỗ output/ID hoặc phê duyệt dữ liệu.",
                },
                ensure_ascii=False,
            )
        )
        return 0

    try:
        # Atomic mkdir chặn hai tiến trình cùng output trước khi bật camera.
        output.mkdir(mode=0o700)
        return collect(args, participant, run_id, output, model_path, model_sha256)
    except (OSError, RuntimeError, ValueError):
        print("Thu chưa hoàn tất; giữ nguyên directory dở, không tự xóa/ghi lại.", file=sys.stderr)
        return 1


def collect(args, participant, run_id, output, model_path, model_sha256) -> int:

    print(f"Kịch bản {args.scenario}: {SCENARIOS[args.scenario]}")
    for remaining in range(args.countdown_s, 0, -1):
        print(f"Bắt đầu sau {remaining} giây...", flush=True)
        time.sleep(1)
    print("BẮT ĐẦU", flush=True)

    started = datetime.now(UTC)
    metadata = None
    if args.frontend_like:
        rows, frame_size, metadata = record_frontend_like(
            args.camera,
            args.duration_s,
            args.width,
            args.height,
            model_path,
        )
    else:
        rows, frame_size = record(
            args.camera,
            args.duration_s,
            args.width,
            args.height,
            model_path,
        )
    if not rows:
        print("Lỗi: không đọc được khung hình nào, không ghi gì", file=sys.stderr)
        return 1

    if sha256_file(model_path) != model_sha256:
        raise RuntimeError("Model thay đổi trong lúc thu")
    frames_path = output / f"{run_id}.csv"
    write_frames(frames_path, rows)
    if metadata is not None:
        metadata_path = output / f"{run_id}.capture.json"
        with private_new_file(metadata_path) as stream:
            stream.write(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n")
        print("Capture metadata:", metadata)
    summary = summarize(rows)
    write_run(
        output / "runs.csv",
        {
            "run_id": run_id,
            "participant": participant,
            "scenario": args.scenario,
            "lighting": args.lighting,
            "distance_cm": args.distance_cm,
            "camera": args.camera,
            "width": frame_size[0],
            "height": frame_size[1],
            "duration_s": args.duration_s,
            "frames": summary["frames"],
            "frames_one_face": summary["frames_one_face"],
            "started_utc": started.isoformat(timespec="seconds"),
            "model_sha256": model_sha256,
            "git_commit": git_commit(),
        },
    )

    artifacts = [frames_path, output / "runs.csv"]
    if metadata is not None:
        artifacts.append(metadata_path)
    with private_new_file(output / "collection_receipt.json") as stream:
        json.dump(
            {
                "schema_version": 1,
                "run_id": run_id,
                "files_sha256": {f.name: sha256_file(f) for f in artifacts},
                "collector_sha256": sha256_file(Path(__file__)),
                "approval": "NOT_REVIEWED",
            },
            stream,
            ensure_ascii=False,
            indent=2,
        )

    print(f"Đã ghi {frames_path}")
    print(f"Số khung: {summary['frames']} (đúng 1 mặt: {summary['frames_one_face']})")
    for key in ("ear_eye_33", "ear_eye_362"):
        stats = summary.get(key)
        if stats:
            print(
                f"{key}: min={stats['min']:.3f} median={stats['median']:.3f} max={stats['max']:.3f}"
            )
    print("Không có ảnh nào được lưu.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
