"""Chỉ tạo CSV số và metadata giả trong thư mục test; không tạo ảnh."""

import csv
import hashlib
import json
from pathlib import Path


def write_csv(path: Path, rows: list[dict], columns: list[str] | None = None) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns or list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def read_csv(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def approval(directory: Path, run_id: str) -> dict:
    run = next(r for r in read_csv(directory / "runs.csv") if r["run_id"] == run_id)
    slot = next(r for r in read_csv(directory / "collection_plan_60.csv") if r["run_id"] == run_id)
    evidence = {
        "run": run,
        "slot": slot,
        "frames_sha256": hashlib.sha256((directory / f"{run_id}.csv").read_bytes()).hexdigest(),
        "capture_sha256": hashlib.sha256(
            (directory / f"{run_id}.capture.json").read_bytes()
        ).hexdigest(),
    }
    digest = hashlib.sha256(
        json.dumps(evidence, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return {
        "run_id": run_id,
        "decision": "APPROVED",
        "reviewer": "R01",
        "reviewed_at": "2026-11-23T00:00:00+07:00",
        "evidence_sha256": digest,
    }


def make_dataset(directory: Path) -> None:
    registry, plan = [], []
    for run_id, scenario, blink, repeat in [
        ("r1", "live_blink", True, 1),
        ("r2", "live_blink", False, 2),
        ("r3", "spoof_print", False, 1),
        ("r4", "spoof_screen", True, 1),
    ]:
        ears = [0.3] * 10 + ([0.05] * 3 if blink else []) + [0.3] * 10
        frames = [
            {
                "t_ms": i * 33 + int(run_id[1:]) / 10,
                "n_faces": 1,
                "ear_eye_33": ear,
                "ear_eye_362": ear,
                "detect_ms": 1,
            }
            for i, ear in enumerate(ears)
        ]
        write_csv(directory / f"{run_id}.csv", frames)
        duration = len(frames) * 0.033
        metadata = {
            "mode": "frontend_like",
            "capture_duration_s": duration,
            "capture_fps": round(len(frames) / duration, 2),
            "source_resolutions": [[1280, 720]],
            "output_resolution": [640, 360],
            "jpeg_quality": 80,
            "jpeg_frames": len(frames),
            "total_jpeg_bytes": 10000,
            "timestamps": "measured_at_capture",
        }
        (directory / f"{run_id}.capture.json").write_text(json.dumps(metadata), encoding="utf-8")
        registry.append(
            {
                "run_id": run_id,
                "participant": "P01",
                "scenario": scenario,
                "lighting": "normal",
                "distance_cm": 50,
                "camera": 0,
                "width": 640,
                "height": 360,
                "duration_s": duration,
                "frames": len(frames),
                "frames_one_face": len(frames),
                "started_utc": "2026-11-22T00:00:00+00:00",
                "git_commit": "b531c1a",
                "model_sha256": "a" * 64,
            }
        )
        plan.append(
            {
                "participant": "P01",
                "scenario": scenario,
                "repeat": repeat,
                "duration_s": duration,
                "distance_cm": 50,
                "lighting": "normal",
                "status": "DONE",
                "run_id": run_id,
                "notes": "synthetic",
            }
        )
    write_csv(directory / "runs.csv", registry)
    write_csv(directory / "collection_plan_60.csv", plan)
    write_csv(directory / "excluded_runs.csv", [], ["run_id", "reason"])
    write_csv(directory / "approved_runs.csv", [approval(directory, r["run_id"]) for r in registry])
