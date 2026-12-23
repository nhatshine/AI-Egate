"""Smoke ArcFace production, chỉ sau review quyền sử dụng; không tải artifact.

Không phải benchmark hoặc nghiệm thu danh tính. Cần network namespace chỉ có lo.
Receipt là xác nhận của con người, không phải giấy phép hoặc chữ ký xác thực.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import resource
import socket
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
for source in (REPO, REPO / "ai", REPO / "backend"):
    sys.path.insert(0, str(source))

ARCFACE_SHA256 = "6336979c0c602cae08d1122a66f4dfb862d059bbcd8ef80306aef2b2249b0c93"
SCOPES = {
    "research",
    "thesis_defense",
    "academic_demo",
    "customer_demo",
    "contract_handover",
    "deployment",
    "commercial_use",
}
CASES = {"reference", "probe", "no_face", "multiple_faces"}


def external(path: Path) -> Path:
    value = path.resolve()
    if value == REPO or REPO in value.parents or value in REPO.parents:
        raise ValueError("Chỉ dùng thư mục/ảnh/receipt bên ngoài repository")
    return value


def isolated_network() -> None:
    # Chặn cả downloader native bằng namespace của hệ điều hành, không chỉ socket Python.
    # Không tự tạo namespace hoặc yêu cầu quyền root trong chương trình.
    if sys.platform != "linux" or {name for _, name in socket.if_nameindex()} != {"lo"}:
        raise RuntimeError("Cần Linux network namespace riêng chỉ có interface lo")


def confirmed(record: dict) -> None:
    if (
        not isinstance(record, dict)
        or record.get("approved") is not True
        or not all(
            isinstance(record.get(key), str) and record[key].strip()
            for key in ("reviewer", "reviewed_at", "evidence")
        )
    ):
        raise ValueError("Thiếu xác nhận quyền sử dụng/evidence từ người có trách nhiệm")


def preflight(receipt: Path, model_home: Path) -> tuple[dict, dict, dict[str, Path]]:
    """Chỉ metadata và hash file; không import DeepFace, không inference/ghi file."""
    from kiosk_ai.face.evaluation import digest

    from ai.experiments.face_verification import runtime_record

    model_home = external(model_home)
    record = json.loads(external(receipt).read_text(encoding="utf-8"))
    if record.get("schema_version") != 1:
        raise ValueError("Sai phiên bản receipt")
    rights = record.get("model_rights", {})
    confirmed(rights)
    if (
        rights.get("artifact_sha256") != ARCFACE_SHA256
        or not isinstance(rights.get("scopes"), list)
        or not SCOPES.issubset(set(rights["scopes"]))
    ):
        raise ValueError("Quyền weights chưa bao phủ artifact/phạm vi triển khai dự kiến")
    images = record.get("images", {})
    if not isinstance(images, dict) or set(images) != CASES:
        raise ValueError("Cần đủ bốn trường hợp ảnh smoke được duyệt")
    paths = {}
    for case, permission in images.items():
        confirmed(permission)
        if permission.get("purpose") != "smoke_only":
            raise ValueError("Ảnh smoke phải tách khỏi calibration/test")
        source = Path(permission["path"])
        if not source.is_absolute():
            raise ValueError("Receipt phải gắn với đường dẫn ảnh tuyệt đối đã review")
        path = external(source)
        if not path.is_file():
            raise ValueError("Thiếu ảnh smoke được duyệt")
        paths[case] = path
    os.environ["DEEPFACE_HOME"] = str(model_home)
    snapshot = runtime_record(model_home)
    if (
        snapshot["versions"]["deepface"] != "0.0.104"
        or snapshot["weights"]["arcface_weights.h5"] != ARCFACE_SHA256
        or digest(snapshot) != digest(record.get("runtime"))
    ):
        raise ValueError("Runtime/weights/cascade không khớp receipt đã review")
    artifacts = record.get("artifacts", {})
    if set(artifacts) != set(snapshot["weights"]):
        raise ValueError("Thiếu provenance cho weights hoặc cascade thực sự được chọn")
    for name, sha in snapshot["weights"].items():
        item = artifacts[name]
        if item.get("sha256") != sha or not all(
            isinstance(item.get(key), str) and item[key].strip()
            for key in ("source_url", "revision", "license_evidence")
        ):
            raise ValueError("Artifact thiếu nguồn pin/checksum/điều khoản")
    return record, snapshot, paths


def smoke(receipt: Path, model_home: Path, output: Path) -> dict:
    import cv2
    import numpy as np
    from app.services.embedding_store import load_embedding
    from kiosk_ai import pipeline
    from kiosk_ai.face import embedder, shared
    from kiosk_ai.face.evaluation import digest
    from kiosk_ai.face.provenance import (
        ReferenceArtifact,
        validate_reference,
        validate_vector,
    )

    from ai.experiments.face_verification import assert_runtime_snapshot, publish_scores
    from scripts.ai.build_reference_embeddings import enroll

    isolated_network()
    record, snapshot, paths = preflight(receipt, model_home)
    output = external(output)
    # Toàn bộ run phải mới. Không tự xóa nếu ghi dở, lỗi quyền hay runtime thay đổi.
    if output.exists() or output.is_symlink():
        raise FileExistsError("Không ghi đè thư mục smoke")
    if embedder._MODEL_INITIALIZED:
        raise RuntimeError("Cần tiến trình mới để đo cold initialization")
    output.mkdir(mode=0o700)

    def check():
        isolated_network()
        assert_runtime_snapshot(snapshot, model_home)

    timings = {}

    def timed(label, operation):
        check()
        start = time.perf_counter()
        value = operation()
        timings[label] = time.perf_counter() - start
        check()
        return value

    timed("model_initialization", embedder.warmup_face_model)
    ref = output / "reference.npy"
    timed("enrollment", lambda: enroll(paths["reference"], ref, model_home))
    artifact = timed("backend_loader", lambda: load_embedding(ref.name, data_dir=output))
    reference = validate_reference(artifact, snapshot["face_contract"])

    def decode(case):
        # Không truyền đường dẫn riêng tư vào logger native của imread khi file lỗi.
        image = cv2.imdecode(
            np.frombuffer(paths[case].read_bytes(), dtype=np.uint8), cv2.IMREAD_COLOR
        )
        if image is None:
            raise ValueError("Không decode được ảnh smoke")
        return image

    repeated = timed("repeat_reference", lambda: shared.extract_face_embedding(decode("reference")))
    repeated = validate_vector(repeated, require_float32=True)
    probe = decode("probe")
    result = timed("verification", lambda: pipeline.verify_face_pipeline(probe, artifact))
    if result.get("status") != "ok" or not np.isfinite(result.get("similarity", np.nan)):
        raise RuntimeError("Verification smoke không trả cosine hợp lệ")
    # Không đặt tolerance sinh trắc học hoặc ngưỡng danh tính từ smoke.
    errors = {}
    for case, expected in (("no_face", "FACE_NOT_DETECTED"), ("multiple_faces", "MULTIPLE_FACES")):
        response = timed(
            case, lambda case=case: pipeline.verify_face_pipeline(decode(case), artifact)
        )
        errors[case] = response.get("error_code")
        if response.get("status") != "error" or errors[case] != expected:
            raise RuntimeError("Trường hợp âm smoke không trả mã lỗi dự kiến")

    # Cố ý làm hỏng bản sao trong RAM, không sửa artifact đã enrollment.
    metadata = json.loads(artifact.metadata)
    metadata["embedding_sha256"] = "0" * 64
    invalid = ReferenceArtifact(artifact.embedding, json.dumps(metadata).encode())
    response = timed("invalid_provenance", lambda: pipeline.verify_face_pipeline(probe, invalid))
    if response.get("status") != "error" or response.get("error_code") != "MODEL_ERROR":
        raise RuntimeError("Provenance sai không fail-closed")
    check()
    report = {
        "schema_version": 1,
        "kind": "ARCFACE_SMOKE_NOT_BENCHMARK_NOT_KPI",
        "runtime": snapshot,
        "runtime_sha256": digest(snapshot),
        "approval_receipt_sha256": digest(record),
        "timings_seconds": timings,
        "peak_process_rss_kib_linux": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        "embedding": {"dimension": 512, "dtype": "float32", "finite_nonzero": True},
        "repeat_max_absolute_delta": float(np.max(np.abs(reference - repeated))),
        "repeat_cosine": pipeline.verify_match(repeated, reference)["similarity"],
        "probe_cosine": result["similarity"],
        "negative_errors": errors,
        "invalid_provenance": "MODEL_ERROR",
        "model_error_fault_injection": "UNIT_TEST_ONLY_NOT_REAL_FAULT",
        "threshold": None,
    }
    # Mọi kiểm tra phải qua trước công bố result. Artifact dở giữ nguyên, không tái dùng.
    publish_scores(output / "smoke_report.json", report, model_home)
    return copy.deepcopy(report)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--model-home", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--preflight-only", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.preflight_only:
            preflight(args.receipt, args.model_home)
            print("Preflight đạt; chưa load model hoặc inference.")
        else:
            if args.output is None:
                parser.error("Smoke cần --output là thư mục mới ngoài repository")
            smoke(args.receipt, args.model_home, args.output)
            print("Smoke hoàn tất; chưa đánh giá danh tính hoặc KPI FAR/FRR.")
    except Exception:  # noqa: BLE001
        # Không in exception, đường dẫn ảnh hay receipt quyền sử dụng riêng tư.
        print(
            "Smoke/preflight dừng: kiểm tra quyền sử dụng, artifact, runtime và cách ly mạng.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
