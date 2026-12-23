"""Quy trình Face độc lập; không tự tải ảnh hoặc weights khi chưa có quyền sử dụng.

Các bước: download-lfw / index / prepare / pilot / score / calibrate / evaluate.
Mọi artifact chỉ được ghi mới trong thư mục ngoài Git hoặc bị Git bỏ qua.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import resource
import socket
import subprocess
import tarfile
import tempfile
import time
import urllib.request
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

from kiosk_ai.face.evaluation import (
    RuntimeChangedError,
    ScoringSystemError,
    calibrate,
    digest,
    evaluate,
    file_sha,
    make_plan,
    run_pairs,
    validate_images,
    validate_plan,
    write_new,
)

LFW_URL = "https://ndownloader.figshare.com/files/5976018"
LFW_SHA256 = "055f7d9c632d7370e6fb4afc7468d40f970c34a80d4c6f50ffec63f5a8d536c0"
LFW_SOURCE = "https://github.com/scikit-learn/scikit-learn/blob/main/sklearn/datasets/_lfw.py"
REPO = Path(__file__).resolve().parents[2]


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def private_work(path: Path) -> Path:
    path = path.resolve()
    liveness = REPO / "ai/experiments/results/liveness"
    if path == liveness or liveness in path.parents or path in liveness.parents:
        raise ValueError("Không dùng thư mục Liveness cho Face")
    if REPO == path or REPO in path.parents:
        check = subprocess.run(
            ["git", "check-ignore", "-q", str(path / "artifact.json")], cwd=REPO, check=False
        )
        if check.returncode != 0:
            raise ValueError("Thư mục làm việc trong repo phải được .gitignore")
    path.mkdir(parents=True, exist_ok=True)
    return path


def rights_record(path: Path, dataset: str) -> dict:
    record = load(path)
    if (
        record.get("dataset") != dataset
        or record.get("permitted") is not True
        or not all(record.get(k) for k in ("reviewer", "terms_url", "scope", "reviewed_at"))
    ):
        raise ValueError("Chưa có xác nhận quyền sử dụng cho dataset/phạm vi này")
    # Đây là bản ghi do người có trách nhiệm cung cấp, không phải giấy phép tự sinh.
    return record


def unpack_verified(archive: Path, destination: Path, expected_sha: str) -> None:
    if file_sha(archive) != expected_sha:
        raise ValueError("Archive checksum không khớp")
    if destination.exists():
        raise FileExistsError("Không giải nén đè dataset cũ")
    with tarfile.open(archive) as handle:
        members = handle.getmembers()
        if any(
            m.issym()
            or m.islnk()
            or not (m.isfile() or m.isdir())
            or Path(m.name).is_absolute()
            or ".." in Path(m.name).parts
            for m in members
        ):
            raise ValueError("Archive chứa đường dẫn/link không an toàn")
        handle.extractall(destination, members=members, filter="data")


def download_lfw(work: Path, rights: Path) -> None:
    record = rights_record(rights, "LFW")
    archive = work / "lfw.tgz"
    if archive.exists():
        raise FileExistsError("Archive đã có; không tải đè")
    with urllib.request.urlopen(LFW_URL, timeout=60) as source, archive.open("xb") as target:
        while chunk := source.read(1024 * 1024):
            target.write(chunk)
    unpack_verified(archive, work / "dataset", LFW_SHA256)
    write_new(
        work / "download_provenance.json",
        {
            "dataset": "LFW",
            "variant": "original-unfunneled",
            "url": LFW_URL,
            "archive_sha256": file_sha(archive),
            "checksum_source": LFW_SOURCE,
            "rights_record_sha256": digest(record),
            "note": "Checksum/mã nguồn sklearn không phải giấy phép ảnh LFW.",
        },
    )


def index_images(root: Path) -> list[dict]:
    from PIL import Image

    images = []
    for path in sorted(root.glob("*/*")):
        if path.suffix.lower() not in {".jpg", ".jpeg", ".png", ".ppm", ".pgm"}:
            continue
        if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
            raise ValueError("Không index symlink/ảnh không thường")
        with Image.open(path) as picture:
            picture.load()
            width, height = picture.size
            pixel_sha = digest(
                {
                    "mode": picture.mode,
                    "size": [width, height],
                    "pixels": hashlib.sha256(picture.tobytes()).hexdigest(),
                }
            )
        images.append(
            {
                "path": str(path.relative_to(root)),
                "identity": path.parent.name,
                "sha256": file_sha(path),
                "pixel_sha256": pixel_sha,
                "width": width,
                "height": height,
            }
        )
    validate_images(images)
    return images


def runtime_record(model_home: Path) -> dict:
    """Không import DeepFace hoặc kích hoạt downloader ở bước fingerprint."""
    if os.environ.get("DEEPFACE_BACKEND_ENGINE", "tensorflow").strip().lower() != "tensorflow":
        raise ValueError("Benchmark này chỉ hỗ trợ runtime TensorFlow đã khảo sát")
    modules = list((REPO / "ai/kiosk_ai/face").glob("*.py")) + [REPO / "ai/kiosk_ai/pipeline.py"]
    deepface_root = Path(importlib.metadata.distribution("deepface").locate_file("deepface"))
    dependencies = [
        deepface_root / name
        for name in (
            "DeepFace.py",
            "modules/representation.py",
            "modules/detection.py",
            "modules/preprocessing.py",
            "modules/modeling.py",
            "commons/backend_utils.py",
            "models/facial_recognition/tf/ArcFace.py",
            "models/face_detection/opencv/OpenCv.py",
        )
    ]
    from kiosk_ai.face.provenance import runtime_contract

    contract = runtime_contract(model_home=model_home)
    versions = contract["execution_contract"]["versions"]
    return {
        "scoring_version": "runtime-guarded-cache-v2",
        "face_contract": contract,
        "versions": versions,
        "backend_engine": "tensorflow",
        "tf_use_legacy_keras": "1",
        "project_sources": {str(p.relative_to(REPO)): file_sha(p) for p in modules},
        "dependency_sources": {
            str(p.relative_to(deepface_root)): file_sha(p) for p in dependencies
        },
        "weights": contract["execution_contract"]["weights"],
        "embedding_policy": "both images: cv2 BGR -> CLAHE LAB -> runtime get_face_embedding",
        "comparison": "runtime verify_match; cosine >= threshold; no rounding",
    }


@contextmanager
def no_python_network():
    """Chặn downloader Python khi suy luận; chỉ dùng weights đã được chuẩn bị offline."""
    original = socket.socket.connect

    def denied(*args, **kwargs):
        raise RuntimeError("Không cho phép kết nối mạng trong benchmark")

    socket.socket.connect = denied
    try:
        yield
    finally:
        socket.socket.connect = original


def assert_runtime_snapshot(snapshot: dict, model_home: Path) -> None:
    """Đối chiếu fingerprint đầy đủ và contract hiệu lực (DEEPFACE_HOME hiện tại)."""
    from kiosk_ai.face.provenance import runtime_contract

    try:
        if digest(runtime_record(model_home)) != digest(snapshot) or digest(
            runtime_contract()
        ) != digest(snapshot["face_contract"]):
            raise RuntimeChangedError("MODEL_ERROR: runtime fingerprint thay đổi trong scoring run")
    except RuntimeChangedError:
        raise
    except Exception as exc:
        raise RuntimeChangedError("MODEL_ERROR: không thể xác minh runtime offline") from exc


def publish_scores(output: Path, result: dict, model_home: Path) -> None:
    """Staging riêng và công bố bằng hard link độc quyền; không ghi JSON dở ra output."""
    assert_runtime_snapshot(result["runtime"], model_home)
    if result["runtime_sha256"] != digest(result["runtime"]):
        raise RuntimeChangedError("MODEL_ERROR: fingerprint kết quả không khớp runtime")
    staging = Path(tempfile.mkdtemp(prefix=".score-staging-", dir=output.parent))
    staged = staging / "scores.json"
    write_new(staged, result)
    staged.chmod(0o600)
    assert_runtime_snapshot(result["runtime"], model_home)
    os.link(staged, output)  # atomic, từ chối khi output đã tồn tại


def publish_cache(staging: Path, cache: Path, fingerprint: str, check) -> None:
    check()
    if any(staging.glob("*.npy")):
        runs = cache / "v2" / fingerprint / "runs"
        runs.mkdir(parents=True, exist_ok=True)
        check()
        staging.rename(runs / staging.name)  # công bố cả generation, không merge/ghi đè


def score_runtime(
    plan: dict,
    root: Path,
    model_home: Path,
    cache: Path,
    split: str,
    pilot: bool,
    lock: dict | None,
) -> dict:
    import numpy as np
    from kiosk_ai.face.provenance import read_reference, save_reference, validate_reference

    validate_plan(plan)
    os.environ["DEEPFACE_HOME"] = str(model_home.resolve())
    try:
        runtime = runtime_record(model_home)
    except Exception as exc:
        raise RuntimeChangedError("MODEL_ERROR: không thể xác minh model/engine offline") from exc
    fingerprint = digest(runtime)
    if split == "test" and (
        not lock or lock["plan_sha256"] != digest(plan) or lock["runtime_sha256"] != fingerprint
    ):
        raise ValueError("Chưa khóa đúng plan/runtime trước khi đọc ảnh test")

    def check():
        assert_runtime_snapshot(runtime, model_home)

    check()
    image_index = {row["path"]: row for row in plan["images"]}
    staging_root = cache / ".staging"
    staging_root.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix="run-", dir=staging_root))
    committed = cache / "v2" / fingerprint / "runs"

    @lru_cache(maxsize=128)
    def cached_vector(relative: str):
        import cv2
        from kiosk_ai.face.shared import extract_face_embedding

        check()
        row = image_index[relative]
        path = root / relative
        if path.is_symlink() or path.parent.is_symlink() or file_sha(path) != row["sha256"]:
            raise ValueError("Ảnh thay đổi sau khi khóa plan")
        name = digest({"image": row["sha256"], "runtime": fingerprint}) + ".npy"
        # Cache v1 không có provenance được bảo lưu nhưng không tái sử dụng.
        candidates = [staging / name, *sorted(committed.glob("*/" + name))]
        for target in candidates:
            check()
            if target.exists():
                check()
                try:
                    vector = validate_reference(read_reference(target), runtime["face_contract"])
                except (OSError, ValueError, TypeError) as exc:
                    raise ScoringSystemError("MODEL_ERROR: cache embedding không hợp lệ") from exc
                check()
                return vector
        image = cv2.imread(str(path), cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError("Không decode được ảnh")
        check()
        try:
            vector = extract_face_embedding(image)
        except Exception:
            check()  # runtime đổi là lỗi toàn run, không phải lỗi riêng ảnh
            raise
        check()
        try:
            save_reference(staging / name, vector, runtime["face_contract"])
        except (OSError, ValueError, TypeError) as exc:
            raise ScoringSystemError("MODEL_ERROR: không thể ghi cache staging") from exc
        check()
        return np.asarray(vector, dtype=np.float32)

    def cached(relative: str):
        check()  # cả memory-cache hit cũng phải kiểm tra runtime
        value = cached_vector(relative)
        check()
        return value

    start = time.perf_counter()
    with no_python_network():
        from kiosk_ai.face.matcher import verify_match

        result = run_pairs(plan, split, lambda row: cached(row["path"]), verify_match, pilot)
    check()
    result.update(
        runtime=runtime,
        runtime_sha256=fingerprint,
        elapsed_seconds=time.perf_counter() - start,
        peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
    )
    if lock:
        result["lock_sha256"] = digest(lock)
    publish_cache(staging, cache, fingerprint, check)
    check()
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-dir", type=Path, required=True)
    sub = parser.add_subparsers(dest="command", required=True)
    fetch = sub.add_parser("download-lfw")
    fetch.add_argument("--rights-record", type=Path, required=True)
    index = sub.add_parser("index")
    index.add_argument("--images-root", type=Path, required=True)
    index.add_argument("--dataset", required=True)
    index.add_argument("--rights-record", type=Path, required=True)
    prepare = sub.add_parser("prepare")
    prepare.add_argument("--seed", type=int, default=20261123)
    prepare.add_argument("--pairs-per-class", type=int, default=1000)
    for command in ("pilot", "score"):
        score = sub.add_parser(command)
        score.add_argument("--images-root", type=Path, required=True)
        score.add_argument("--model-home", type=Path, required=True)
        score.add_argument("--split", choices=["calibration", "test"], default="calibration")
    sub.add_parser("calibrate")
    sub.add_parser("evaluate")
    args = parser.parse_args(argv)
    work = private_work(args.work_dir)
    try:
        if args.command == "download-lfw":
            download_lfw(work, args.rights_record)
        elif args.command == "index":
            rights = rights_record(args.rights_record, args.dataset)
            images = index_images(args.images_root)
            if args.dataset == "LFW" and (
                len(images) != 13233 or len({r["identity"] for r in images}) != 5749
            ):
                raise ValueError("LFW không đủ 13233 ảnh / 5749 identity")
            write_new(
                work / "index.json",
                {"dataset": args.dataset, "images": images, "rights_record_sha256": digest(rights)},
            )
        elif args.command == "prepare":
            index = load(work / "index.json")
            plan = make_plan(index["images"], args.seed, pairs_per_class=args.pairs_per_class)
            plan["index_sha256"] = digest(index)
            write_new(work / "plan.json", plan)
        elif args.command in {"pilot", "score"}:
            plan = load(work / "plan.json")
            pilot = args.command == "pilot"
            lock = load(work / "threshold_lock.json") if args.split == "test" else None
            if pilot and plan["pairs_per_class_per_split"] < 10:
                raise ValueError("Pilot thực tế cần 10 same + 10 diff trên calibration")
            if not pilot:
                smoke = load(work / "pilot_scores.json")
                if (
                    smoke["plan_sha256"] != digest(plan)
                    or smoke["runtime_sha256"] != digest(runtime_record(args.model_home))
                    or len(smoke["pairs"]) != 20
                    or not any(r["status"] == "OK" for r in smoke["pairs"])
                ):
                    raise ValueError("Pilot chưa có cặp thành công hoặc khác plan")
            output = work / ("pilot_scores.json" if pilot else args.split + "_scores.json")
            if output.exists():
                raise FileExistsError(output)
            result = score_runtime(
                plan,
                args.images_root,
                args.model_home,
                work / "embeddings",
                args.split,
                pilot,
                lock,
            )
            publish_scores(output, result, args.model_home)
        elif args.command == "calibrate":
            lock = calibrate(load(work / "calibration_scores.json"), load(work / "plan.json"))
            write_new(work / "threshold_lock.json", lock)
        elif args.command == "evaluate":
            result = evaluate(
                load(work / "test_scores.json"),
                load(work / "plan.json"),
                load(work / "threshold_lock.json"),
            )
            write_new(work / "test_report.json", result)
    except (OSError, ValueError, KeyError, ImportError, ScoringSystemError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
