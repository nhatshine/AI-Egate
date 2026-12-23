"""Grid calibration chỉ nhận workspace P01–P04 đã duyệt; không nạp camera/model."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from collections import Counter
from dataclasses import asdict
from itertools import product
from pathlib import Path

from kiosk_ai.liveness.audit import (
    APPROVAL_FIELDS,
    PLAN_FIELDS,
    RUN_FIELDS,
    SAFE_ID,
    _aware_date,
    _table,
    audit_dataset,
)
from kiosk_ai.liveness.checker import LivenessConfig, evaluate_ear_series

REPO = Path(__file__).resolve().parents[2]
PARTICIPANTS = {"P01", "P02", "P03", "P04"}
SCENARIOS = {"live_natural", "live_blink", "eyes_closed", "spoof_print", "spoof_screen"}
GRID = {
    "ear_threshold": [0.12, 0.14, 0.16, 0.18, 0.20],
    "min_consecutive_frames": [2, 3],
    "min_blinks": [1, 2],
    "min_valid_frames": [20, 60],
}
RULE = "coverage20-spoof-closed-live-lexicographic-v1"


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical(value) -> str:
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))


def code_fingerprint() -> str:
    files = [Path(__file__), REPO / "ai/kiosk_ai/types.py"] + sorted(
        (REPO / "ai/kiosk_ai/liveness").glob("*.py")
    )
    return digest(
        canonical({str(p.relative_to(REPO)): digest(p.read_bytes()) for p in files}).encode()
    )


def configurations():
    return [dict(zip(GRID, values, strict=True)) for values in product(*GRID.values())]


def metrics(rows: list[dict]) -> dict:
    counts = Counter(r["status"] for r in rows)
    total = len(rows)
    decided = counts["pass"] + counts["fail"]
    return {
        "total": total,
        "pass": counts["pass"],
        "fail": counts["fail"],
        "insufficient_data": counts["insufficient_data"],
        "decided": decided,
        "coverage": decided / total if total else None,
        "acceptance_all_runs": counts["pass"] / total if total else None,
        "rejection_all_runs": counts["fail"] / total if total else None,
        "acceptance_decided_only": counts["pass"] / decided if decided else None,
    }


def evaluate_grid(runs: list[dict], configs: list[dict] | None = None) -> list[dict]:
    """Chỉ wrapper quanh checker production; không chọn hoặc khóa ngưỡng."""
    results = []
    for parameters in configs if configs is not None else configurations():
        config = LivenessConfig(**parameters)
        rows = []
        for run in runs:
            samples = run["samples"]
            outcome = evaluate_ear_series(
                [s["n_faces"] for s in samples], [s["ear"] for s in samples], config
            )
            status = outcome.status.value
            if outcome.error_code.value == "model_error" or status not in {
                "pass",
                "fail",
                "insufficient_data",
            }:
                raise RuntimeError("Lỗi hệ thống, không gộp vào FAIL")
            rows.append(
                {
                    "run_id": run["run_id"],
                    "participant": run["participant"],
                    "scenario": run["scenario"],
                    "status": status,
                    "error_code": outcome.error_code.value,
                    "valid_frames": outcome.frames_used,
                    "total_frames": len(samples),
                }
            )
        by_scenario = {
            s: metrics([r for r in rows if r["scenario"] == s]) for s in sorted(SCENARIOS)
        }
        live = [r for r in rows if r["scenario"] in {"live_natural", "live_blink"}]
        results.append(
            {
                "parameters": asdict(config),
                "runs": rows,
                "overall": metrics(rows),
                "by_scenario": by_scenario,
                "by_participant": {
                    p: metrics([r for r in rows if r["participant"] == p])
                    for p in sorted({r["participant"] for r in rows})
                },
                "live": metrics(live),
                "spoof": metrics([r for r in rows if r["scenario"].startswith("spoof_")]),
            }
        )
    return results


def rank_candidates(results: list[dict]) -> list[dict]:
    """Baseline tương ứng cùng EAR/consecutive/blinks, valid_frames=20."""
    baselines = {
        tuple(r["parameters"][k] for k in list(GRID)[:3]): r
        for r in results
        if r["parameters"]["min_valid_frames"] == 20
    }
    eligible = []
    for result in results:
        key = tuple(result["parameters"][k] for k in list(GRID)[:3])
        if key not in baselines:
            raise ValueError("Thiếu baseline tương ứng min_valid_frames=20")
        missing = {r["run_id"] for r in result["runs"] if r["status"] == "insufficient_data"}
        baseline_missing = {
            r["run_id"] for r in baselines[key]["runs"] if r["status"] == "insufficient_data"
        }
        result["coverage_eligible"] = missing <= baseline_missing
        result["new_insufficient_run_ids"] = sorted(missing - baseline_missing)
        if result["coverage_eligible"]:
            eligible.append(result)

    def order(r):
        return (
            r["spoof"]["pass"],
            r["by_scenario"]["eyes_closed"]["pass"],
            r["live"]["fail"] + r["live"]["insufficient_data"],
            tuple(r["parameters"][k] for k in GRID),
        )

    return sorted(eligible, key=order)


def no_symlinks(path: Path) -> None:
    if any(p.is_symlink() for p in (path.absolute(), *path.absolute().parents)):
        raise ValueError("Không nhận đường dẫn symlink")


def load_json(raw: bytes):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("JSON chứa khóa trùng")
            result[key] = value
        return result

    return json.loads(raw, object_pairs_hook=unique)


def load_approved_workspace(data: Path, approvals: Path, protocol_path: Path, expected_sha: str):
    for path in (data, approvals, protocol_path):
        no_symlinks(path)
    protocol_raw = protocol_path.read_bytes()
    if digest(protocol_raw) != expected_sha:
        raise ValueError("Protocol SHA-256 không khớp sign-off đã pin")
    protocol = load_json(protocol_raw)
    if not isinstance(protocol, dict):
        raise TypeError("Protocol phải là JSON object")
    if (
        protocol.get("status") != "APPROVED"
        or protocol.get("purpose") != "LIVENESS_CALIBRATION"
        or canonical(protocol.get("grid")) != canonical(GRID)
        or protocol.get("selection_rule") != RULE
        or protocol.get("code_fingerprint") != code_fingerprint()
    ):
        raise ValueError("Giao thức/grid/code chưa được phê duyệt tương thích")
    actors = []
    for key in ("data_owner_confirmation", "independent_reviewer_confirmation"):
        signoff = protocol.get(key, {})
        if not isinstance(signoff, dict):
            raise TypeError("Sign-off phải là JSON object")
        if (
            signoff.get("confirmed") is not True
            or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", signoff.get("actor", ""))
            or not _aware_date(signoff.get("confirmed_at"))
            or not isinstance(signoff.get("evidence_ref"), str)
            or not signoff["evidence_ref"].strip()
        ):
            raise ValueError("Thiếu xác nhận/sign-off bắt buộc")
        actors.append(signoff["actor"])
    if actors[0] == actors[1] or protocol.get("holdout_not_used_for_tuning_confirmed") is not True:
        raise ValueError("Thiếu xác nhận độc lập/holdout")
    registry = _table(data / "runs.csv", RUN_FIELDS)
    plan = _table(data / "collection_plan_60.csv", PLAN_FIELDS)
    approval_rows = _table(approvals, APPROVAL_FIELDS)
    ids = [r["run_id"] for r in registry]
    if (
        not ids
        or len(ids) != len(set(ids))
        or any(not SAFE_ID.fullmatch(i) for i in ids)
        or any(
            r["participant"] not in PARTICIPANTS or r["scenario"] not in SCENARIOS
            for r in registry + plan
        )
        or any(r["status"] != "DONE" for r in plan)
        or set(ids) != {r["run_id"] for r in plan}
        or sorted(ids) != sorted(protocol.get("calibration_run_ids", []))
        or any(r["model_sha256"] != protocol.get("capture_model_sha256") for r in registry)
        or set(ids) != {r["run_id"] for r in approval_rows}
        or any(r["decision"] != "APPROVED" for r in approval_rows)
    ):
        raise ValueError("Cohort chưa duyệt/khác giao thức hoặc chứa holdout")
    allowed = {"runs.csv", "collection_plan_60.csv", "excluded_runs.csv", "approved_runs.csv"}
    allowed |= {i + suffix for i in ids for suffix in (".csv", ".capture.json")}
    files = list(data.iterdir())
    # Đứng trước audit: không để audit mở frame hoặc JSON holdout/mồ côi.
    if any(p.name not in allowed or not p.is_file() or p.is_symlink() for p in files):
        raise ValueError("Workspace không thuần calibration; không đọc artifact ngoài cohort")
    inputs = {p.name: digest(p.read_bytes()) for p in files}
    inputs["approval_manifest"] = digest(approvals.read_bytes())
    if inputs != protocol.get("inputs_sha256"):
        raise ValueError("Fingerprint dữ liệu/manifest không khớp protocol")
    audit = audit_dataset(data, approvals_path=approvals, include_samples=True)
    if (
        not audit["analysis_ready"]
        or audit["counts"]["pending"]
        or audit["counts"]["eligible"] != len(ids)
    ):
        raise ValueError("Audit gate từ chối cohort; không tự giảm mẫu")

    def check():
        for path in (data, approvals, protocol_path):
            no_symlinks(path)
        if (
            {p.name for p in data.iterdir()} != {p.name for p in files}
            or any(p.is_symlink() or digest(p.read_bytes()) != inputs[p.name] for p in files)
            or digest(approvals.read_bytes()) != inputs["approval_manifest"]
            or protocol_path.read_bytes() != protocol_raw
            or code_fingerprint() != protocol["code_fingerprint"]
        ):
            raise ValueError("Fingerprint thay đổi trong run")

    check()
    return audit["runs"], protocol, inputs, check


def git_directory(path: Path) -> bool:
    return (path / ".git").exists()


def run(data: Path, approvals: Path, protocol: Path, protocol_sha: str, output: Path, select=False):
    no_symlinks(output)
    output = output.absolute()
    if (
        output.suffix != ".json"
        or output.exists()
        or not output.parent.is_dir()
        or output.resolve().is_relative_to(data.resolve())
        or any(git_directory(p) for p in (output.parent, *output.parents))
    ):
        raise ValueError("Đầu ra JSON phải mới, ngoài dữ liệu và Git")
    runs, signoff, inputs, check = load_approved_workspace(data, approvals, protocol, protocol_sha)
    if select and signoff.get("candidate_selection_approved") is not True:
        raise ValueError("Chưa cho phép đề xuất candidate")
    results = evaluate_grid(runs)
    ranked = rank_candidates(results)
    report = {
        "schema_version": 1,
        "purpose": "CALIBRATION_NOT_TEST_ACCEPTANCE",
        "protocol_sha256": protocol_sha,
        "inputs_sha256": inputs,
        "code_fingerprint": signoff["code_fingerprint"],
        "python_version": sys.version,
        "configurations": results,
        "candidate_recommendation": ranked[0]["parameters"] if select and ranked else None,
        "official_candidate_locked": False,
        "thresholds_updated": False,
    }
    raw = (json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode()
    check()
    fd, temporary = tempfile.mkstemp(prefix=".liveness-grid-", dir=output.parent)
    with os.fdopen(fd, "wb") as stream:
        stream.write(raw)
    check()
    os.link(temporary, output)  # Atomic exclusive publication; staging giữ khi lỗi.
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("results-dir", "approved-runs", "protocol", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--protocol-sha256", required=True)
    parser.add_argument("--select-candidate", action="store_true")
    args = parser.parse_args(argv)
    try:
        run(
            args.results_dir,
            args.approved_runs,
            args.protocol,
            args.protocol_sha256,
            args.output,
            args.select_candidate,
        )
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        print(
            "Grid từ chối: kiểm tra cohort, phê duyệt, sign-off và fingerprints.", file=sys.stderr
        )
        return 1
    print("Đã ghi báo cáo calibration; không khóa candidate hoặc cập nhật thresholds.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
