"""Kiểm toán CSV Liveness chỉ đọc; DONE không thay thế phê duyệt của người phụ trách.

Không nạp model, ảnh, ngưỡng hoặc tự tạo phê duyệt. Tỷ lệ phát hiện mặt/EAR
không phải điều kiện loại mẫu. Phê duyệt ràng buộc nội dung bằng SHA-256,
không phải chữ ký xác thực danh tính người duyệt.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
from collections import Counter
from datetime import datetime
from itertools import pairwise
from pathlib import Path
from statistics import mean

SCENARIOS = {"live_natural", "live_blink", "eyes_closed", "spoof_print", "spoof_screen", "no_face"}
RUN_FIELDS = {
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
    "git_commit",
    "model_sha256",
}
PLAN_FIELDS = {"participant", "scenario", "repeat", "status", "run_id"}
FRAME_FIELDS = {"t_ms", "n_faces", "ear_eye_33", "ear_eye_362", "detect_ms"}
APPROVAL_FIELDS = {"run_id", "decision", "reviewer", "reviewed_at", "evidence_sha256"}
SAFE_ID = re.compile(r"[A-Za-z0-9_-]+")
SHA256 = re.compile(r"[0-9a-f]{64}")


def _bytes(path: Path) -> bytes:
    if path.is_symlink():
        raise ValueError(f"Không đọc symlink: {path.name}")
    return path.read_bytes()


def _table(path: Path, required: set[str]) -> list[dict]:
    return _table_bytes(_bytes(path), required, path.name)


def _table_bytes(payload: bytes, required: set[str], name: str) -> list[dict]:
    reader = csv.DictReader(io.StringIO(payload.decode("utf-8"), newline=""), strict=True)
    names = reader.fieldnames or []
    if len(names) != len(set(names)) or not required.issubset(names):
        raise ValueError(f"CSV thiếu/trùng cột: {name}")
    rows = list(reader)
    if any(None in row or any(v is None for v in row.values()) for row in rows):
        raise ValueError(f"CSV có dòng thiếu/thừa ô: {name}")
    return rows


def _number(value: object) -> float:
    if isinstance(value, bool):
        raise TypeError("Không nhận bool thay số")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Số không hữu hạn")
    return number


def _integer(value: object, minimum: int = 0) -> int:
    number = _number(value)
    if number < minimum or not number.is_integer():
        raise ValueError("Số nguyên ngoài miền")
    return int(number)


def _aware_date(value: str) -> bool:
    try:
        return datetime.fromisoformat(value).utcoffset() is not None
    except (ValueError, TypeError):
        return False


def _index(rows: list[dict], label: str, errors: list[str]) -> dict[str, dict]:
    result = {}
    for row in rows:
        run_id = row["run_id"]
        if not SAFE_ID.fullmatch(run_id):
            errors.append(f"INVALID_RUN_ID: {label}")
        elif run_id in result:
            errors.append(f"DUPLICATE_RUN_ID: {label}: {run_id}")
        else:
            result[run_id] = row
    return result


def _capture(
    run: dict, rows: list[dict], metadata: dict | None
) -> tuple[list[str], dict, dict, list]:
    """Lỗi cấu trúc/thu tách biệt với việc detector không tìm được mặt hoặc EAR."""
    errors: list[str] = []
    faces, times, ears = [], [], []
    samples = []
    for row in rows:
        try:
            timestamp = _number(row["t_ms"])
            detect_ms = _number(row["detect_ms"])
            n_faces = _integer(row["n_faces"])
            if timestamp < 0 or detect_ms < 0:
                raise ValueError("Thời gian âm")
            times.append(timestamp)
            faces.append(n_faces)
        except (ValueError, TypeError, OverflowError):
            errors.append("INVALID_FRAME_FIELDS")
            continue
        ear = None
        if n_faces == 1:
            try:
                values = [_number(row[key]) for key in ("ear_eye_33", "ear_eye_362")]
                if min(values) < 0:
                    raise ValueError("EAR âm")
                ear = mean(values)
                ears.append(ear)
            except (ValueError, TypeError, OverflowError):
                pass  # Lỗi nhận diện, không âm thầm loại lượt thu.
        samples.append({"t_ms": timestamp, "n_faces": n_faces, "ear": ear})
    if not rows or len(rows) > 150:
        errors.append("FRAME_COUNT_OUT_OF_BOUNDS")
    if any(b <= a for a, b in pairwise(times)):
        errors.append("TIMESTAMPS_NOT_INCREASING")
    one_face = faces.count(1)
    detection = {
        "no_face_frames": faces.count(0),
        "multiple_face_frames": sum(n > 1 for n in faces),
        "one_face_frames": one_face,
        "invalid_ear_frames": one_face - len(ears),
        "valid_ear_frames": len(ears),
        "valid_ear_ratio": len(ears) / len(rows) if rows else None,
    }
    metrics = {
        "frames": len(rows),
        "first_t_ms": times[0] if times else None,
        "last_t_ms": times[-1] if times else None,
        "max_gap_ms": max((b - a for a, b in pairwise(times)), default=None),
    }
    if metadata is None:
        return sorted(set(errors)), detection, metrics, samples
    try:
        duration = _number(metadata["capture_duration_s"])
        fps = _number(metadata["capture_fps"])
        width, height = metadata["output_resolution"]
        width, height = _integer(width, 1), _integer(height, 1)
        source_sizes = metadata["source_resolutions"]
        if not source_sizes or not all(
            len(size) == 2 and all(_integer(v, 1) for v in size) for size in source_sizes
        ):
            errors.append("INVALID_SOURCE_RESOLUTION")
        if not 0 < duration or fps <= 0:
            raise ValueError("Thời lượng/FPS không dương")
        # Sai số làm tròn metadata: duration 0,001 s; FPS 0,01.
        fps_tolerance = 0.005 + len(rows) * 0.0005 / (duration * max(duration - 0.0005, 0.0005))
        if abs(fps - len(rows) / duration) > fps_tolerance + 1e-9:
            errors.append("FPS_METADATA_MISMATCH")
        if times and times[-1] > duration * 1000 + 0.55:
            errors.append("TIMESTAMP_AFTER_CAPTURE")
        if metadata["mode"] != "frontend_like" or metadata["timestamps"] != "measured_at_capture":
            errors.append("UNSUPPORTED_CAPTURE_PROTOCOL")
        if _integer(metadata["jpeg_quality"]) != 80:
            errors.append("JPEG_QUALITY_MISMATCH")
        if _integer(metadata["jpeg_frames"]) != len(rows) or _integer(run["frames"]) != len(rows):
            errors.append("FRAME_COUNT_MISMATCH")
        if _integer(run["frames_one_face"]) != one_face:
            errors.append("ONE_FACE_COUNT_MISMATCH")
        if (width, height) != (_integer(run["width"], 1), _integer(run["height"], 1)):
            errors.append("RESOLUTION_MISMATCH")
        if width > 640 or height > 480:
            errors.append("RESOLUTION_OUT_OF_BOUNDS")
        total_bytes = _integer(metadata["total_jpeg_bytes"], 1)
        if not len(rows) <= total_bytes <= 30 * 1024 * 1024:
            errors.append("JPEG_BYTES_OUT_OF_BOUNDS")
        if (
            not SHA256.fullmatch(run["model_sha256"])
            or not re.fullmatch(r"[0-9a-f]{7,40}", run["git_commit"])
            or not _aware_date(run["started_utc"])
        ):
            errors.append("INVALID_PROVENANCE")
        if _number(run["duration_s"]) <= 0:
            errors.append("INVALID_REQUESTED_DURATION")
        metrics.update(
            capture_fps=fps,
            capture_duration_s=duration,
            output_resolution=[width, height],
            total_jpeg_bytes=total_bytes,
        )
    except (KeyError, ValueError, TypeError, OverflowError):
        errors.append("INVALID_CAPTURE_METADATA")
    return sorted(set(errors)), detection, metrics, samples


def audit_dataset(
    results_dir: Path,
    collection_plan: Path | None = None,
    approvals_path: Path | None = None,
    *,
    include_samples: bool = False,
) -> dict:
    """Trả JSON-serializable report; không ghi bất cứ tệp nào, không tự phê duyệt."""
    results_dir = Path(results_dir)
    plan_path = (
        collection_plan if collection_plan is not None else results_dir / "collection_plan_60.csv"
    )
    approvals_path = (
        approvals_path if approvals_path is not None else results_dir / "approved_runs.csv"
    )
    errors: list[str] = []
    warnings: list[str] = []

    def table(path: Path, fields: set[str]) -> list[dict]:
        try:
            return _table(path, fields)
        except (OSError, ValueError, csv.Error) as exc:
            errors.append(f"INVALID_TABLE: {path.name}: {type(exc).__name__}")
            return []

    registry = _index(table(results_dir / "runs.csv", RUN_FIELDS), "runs.csv", errors)
    plan = table(plan_path, PLAN_FIELDS)
    exclusions = _index(
        table(results_dir / "excluded_runs.csv", {"run_id"}), "excluded_runs.csv", errors
    )
    approvals = _index(table(approvals_path, APPROVAL_FIELDS), "approved_runs.csv", errors)
    slots: set[tuple] = set()
    done: dict[str, dict] = {}
    pending = []
    for row in plan:
        try:
            slot = (row["participant"], row["scenario"], _integer(row["repeat"], 1))
            if (
                not re.fullmatch(r"P\d{2,3}", row["participant"])
                or row["scenario"] not in SCENARIOS
            ):
                raise ValueError("participant/scenario")
        except (ValueError, TypeError, OverflowError):
            errors.append("INVALID_PLAN_SLOT")
            continue
        if slot in slots:
            errors.append("DUPLICATE_PLAN_SLOT")
        slots.add(slot)
        run_id = row["run_id"]
        if row["status"] == "PENDING":
            pending.append(
                {"participant": row["participant"], "scenario": row["scenario"], "repeat": slot[2]}
            )
            if run_id:
                errors.append("PENDING_HAS_RUN_ID")
            continue
        if row["status"] != "DONE":
            errors.append("INVALID_PLAN_STATUS")
        elif not SAFE_ID.fullmatch(run_id):
            errors.append("INVALID_DONE_RUN_ID")
        elif run_id in done:
            errors.append(f"DUPLICATE_PLAN_RUN_ID: {run_id}")
        else:
            done[run_id] = row
    if not done:
        errors.append("NO_DONE_RUNS")
    for run_id in done:
        if run_id not in registry:
            errors.append(f"DONE_MISSING_REGISTRY: {run_id}")
        if run_id in exclusions:
            errors.append(f"DONE_EXCLUDED_CONFLICT: {run_id}")
    for run_id in exclusions.keys() - registry.keys():
        warnings.append(f"EXCLUDED_MISSING_REGISTRY: {run_id}")
    for run_id in exclusions.keys() & registry.keys():
        if any(
            exclusions[run_id][key] != registry[run_id][key]
            for key in {"participant", "scenario"} & exclusions[run_id].keys()
        ):
            errors.append(f"EXCLUSION_REGISTRY_MISMATCH: {run_id}")
    for run_id in approvals.keys() - registry.keys():
        errors.append(f"APPROVAL_MISSING_REGISTRY: {run_id}")
    for run_id in approvals.keys() - done.keys():
        warnings.append(f"APPROVAL_OUTSIDE_PLAN: {run_id}")
    records = []
    for run_id, run in registry.items():
        slot = done.get(run_id)
        record = {
            "run_id": run_id,
            "participant": run["participant"],
            "scenario": run["scenario"],
            "membership": "EXCLUDED"
            if run_id in exclusions
            else "DONE"
            if slot
            else "OUTSIDE_PLAN",
            "collection_errors": [],
            "evidence_errors": [],
            "detection": {},
            "decision": "NOT_EVALUATED",
            "approval": "MISSING",
            "evidence_sha256": None,
            "eligible": False,
        }
        if slot:
            keys = {
                "participant",
                "scenario",
                "duration_s",
                "distance_cm",
                "lighting",
            } & slot.keys()
            for key in keys:
                try:
                    matches = (
                        _number(run[key]) == _number(slot[key])
                        if key in {"duration_s", "distance_cm"}
                        else run[key] == slot[key]
                    )
                except (ValueError, TypeError):
                    matches = False
                if not matches:
                    record["collection_errors"].append(f"PLAN_REGISTRY_MISMATCH: {key}")
        frames_path = results_dir / f"{run_id}.csv"
        capture_path = results_dir / f"{run_id}.capture.json"
        metadata = None
        capture_bytes = None
        try:
            capture_bytes = _bytes(capture_path)
            metadata = json.loads(capture_bytes)
            if not isinstance(metadata, dict):
                raise TypeError("Metadata phải là object")
        except (OSError, ValueError, TypeError) as exc:
            metadata = None
            record["evidence_errors"].append(f"INVALID_CAPTURE_FILE: {type(exc).__name__}")
        try:
            frame_bytes = _bytes(frames_path)
            rows = _table_bytes(frame_bytes, FRAME_FIELDS, frames_path.name)
            record["frames_sha256"] = hashlib.sha256(frame_bytes).hexdigest()
            capture_errors, detection, metrics, samples = _capture(run, rows, metadata)
            record["collection_errors"].extend(capture_errors)
            record.update(detection=detection, capture=metrics)
            if include_samples:
                record["samples"] = samples
                record["frame_rows"] = rows
            if slot and capture_bytes is not None:
                evidence = {
                    "run": run,
                    "slot": slot,
                    "frames_sha256": hashlib.sha256(frame_bytes).hexdigest(),
                    "capture_sha256": hashlib.sha256(capture_bytes).hexdigest(),
                }
                record["evidence_sha256"] = hashlib.sha256(
                    json.dumps(evidence, sort_keys=True, separators=(",", ":")).encode()
                ).hexdigest()
        except (OSError, ValueError, csv.Error, TypeError) as exc:
            record["evidence_errors"].append(f"INVALID_EVIDENCE: {type(exc).__name__}")
        approval = approvals.get(run_id)
        if approval:
            valid = (
                approval["decision"] in {"APPROVED", "REJECTED"}
                and re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", approval["reviewer"])
                and _aware_date(approval["reviewed_at"])
                and SHA256.fullmatch(approval["evidence_sha256"])
            )
            record["approval"] = (
                "INVALID"
                if not valid
                else "REJECTED"
                if approval["decision"] == "REJECTED"
                else "APPROVED"
                if approval["evidence_sha256"] == record["evidence_sha256"]
                else "STALE"
            )
        record["eligible"] = bool(
            slot
            and run_id not in exclusions
            and not record["collection_errors"]
            and not record["evidence_errors"]
            and record["approval"] == "APPROVED"
        )
        records.append(record)
    by_content: dict[str, list[str]] = {}
    for record in records:
        if record["run_id"] in done and record.get("frames_sha256"):
            by_content.setdefault(record["frames_sha256"], []).append(record["run_id"])
    duplicates = [ids for ids in by_content.values() if len(ids) > 1]
    if duplicates:
        errors.append("DUPLICATE_OFFICIAL_FRAME_CONTENT")
    orphan_ids = []
    for path in sorted(results_dir.glob("*.csv")):
        if path.stem in registry or path.is_symlink():
            continue
        try:
            header = next(csv.reader(_bytes(path).decode("utf-8").splitlines()), [])
            if FRAME_FIELDS.issubset(header):
                orphan_ids.append(path.stem)
        except (OSError, ValueError, csv.Error):
            warnings.append("UNREADABLE_UNREGISTERED_CSV")
    for row in pending:
        row["unassigned_run_ids"] = [
            r["run_id"]
            for r in records
            if r["membership"] == "OUTSIDE_PLAN"
            and r["participant"] == row["participant"]
            and r["scenario"] == row["scenario"]
        ]
    ready = bool(done) and not errors and all(r["eligible"] for r in records if r["run_id"] in done)
    return {
        "schema_version": 1,
        "analysis_ready": ready,
        "errors": sorted(set(errors)),
        "warnings": sorted(set(warnings)),
        "selected_run_ids": [r["run_id"] for r in records if r["eligible"]] if ready else [],
        "counts": {
            "registered": len(registry),
            "done": len(done),
            "pending": len(pending),
            "excluded": len(exclusions),
            "eligible": sum(r["eligible"] for r in records),
        },
        "membership_counts": dict(Counter(r["membership"] for r in records)),
        "orphan_frame_ids": orphan_ids,
        "orphan_capture_ids": sorted(
            p.name.removesuffix(".capture.json")
            for p in results_dir.glob("*.capture.json")
            if p.name.removesuffix(".capture.json") not in registry
        ),
        "duplicate_frame_groups": duplicates,
        "pending_slots": pending,
        "runs": records,
    }


def approved_runs(
    results_dir: Path,
    collection_plan: Path | None = None,
    approvals_path: Path | None = None,
) -> list[dict]:
    """Fail-closed: toàn bộ tập DONE chỉ định phải hợp lệ và được phê duyệt."""
    report = audit_dataset(results_dir, collection_plan, approvals_path, include_samples=True)
    if not report["analysis_ready"]:
        raise ValueError(
            "Tập phân tích chưa đủ bằng chứng/phê duyệt; chạy audit_liveness.py để xem chi tiết"
        )
    return [run for run in report["runs"] if run["eligible"]]
