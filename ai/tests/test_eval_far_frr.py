"""Test tính FAR/FRR từ CSV EAR giả (không cần webcam)."""

import csv
import importlib.util
import math
from pathlib import Path

import pytest
from kiosk_ai.liveness.checker import LivenessConfig
from liveness_audit_fixtures import approval, make_dataset, read_csv, write_csv

_PATH = Path(__file__).resolve().parents[1] / "experiments" / "eval_far_frr.py"
_SPEC = importlib.util.spec_from_file_location("eval_far_frr", _PATH)
assert _SPEC is not None
assert _SPEC.loader is not None
eval_far_frr = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(eval_far_frr)

CONFIG = LivenessConfig(
    ear_threshold=0.20, min_consecutive_frames=2, min_blinks=1, min_valid_frames=10
)


def _write_run(directory: Path, run_id: str, scenario: str, blink: bool) -> dict:
    ears = [0.30] * 10 + ([0.05] * 3 if blink else []) + [0.30] * 10
    path = directory / f"{run_id}.csv"
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["t_ms", "n_faces", "ear_eye_33", "ear_eye_362", "detect_ms"])
        for i, ear in enumerate(ears):
            writer.writerow([i * 33, 1, ear, ear, 10.0])
    return {"run_id": run_id, "participant": "P01", "scenario": scenario}


def _make_results(directory: Path) -> None:
    make_dataset(directory)


def test_wilson_bounds() -> None:
    low, high = eval_far_frr.wilson(5, 10)
    assert 0.0 < low < 0.5 < high < 1.0
    assert all(math.isnan(v) for v in eval_far_frr.wilson(0, 0))


def test_parse_sweep() -> None:
    assert eval_far_frr.parse_sweep("0.10:0.14:0.02") == [0.10, 0.12, 0.14]
    with pytest.raises(ValueError, match="STEP"):
        eval_far_frr.parse_sweep("0.1:0.2:0")


def test_summarize_rates(tmp_path: Path) -> None:
    _make_results(tmp_path)
    runs = eval_far_frr.load_runs(tmp_path)
    summary = eval_far_frr.summarize(runs, CONFIG, {"live_blink"}, {"spoof_print", "spoof_screen"})
    assert summary["frr"] == (1, 2)
    assert summary["far"] == (1, 2)


def test_main_single_and_sweep(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _make_results(tmp_path)
    common = [
        "--results-dir", str(tmp_path),
        "--min-consecutive-frames", "2",
        "--min-blinks", "1",
        "--min-valid-frames", "10",
    ]  # fmt: skip
    assert eval_far_frr.main([*common, "--ear-threshold", "0.20"]) == 0
    assert "FRR" in capsys.readouterr().out
    assert eval_far_frr.main([*common, "--sweep", "0.10:0.20:0.05"]) == 0
    assert capsys.readouterr().out.count("\n") == 4


def test_load_run_decimate_and_window(tmp_path: Path) -> None:
    _write_run(tmp_path, "sample", "live_blink", blink=True)
    path = tmp_path / "sample.csv"
    all_faces, _ = eval_far_frr.load_run(path)
    half_faces, half_ears = eval_far_frr.load_run(path, decimate=2)
    assert len(all_faces) == 23
    assert len(half_faces) == len(half_ears) == 12
    window_faces, window_ears = eval_far_frr.load_run(path, start_s=0.1, max_seconds=0.1)
    assert len(window_faces) == len(window_ears) == 3
    both_faces, _ = eval_far_frr.load_run(path, decimate=2, start_s=0.1, max_seconds=0.1)
    assert len(both_faces) == 2


@pytest.mark.parametrize(
    "kwargs",
    [
        {"decimate": 0},
        {"start_s": -1},
        {"max_seconds": 0},
        {"start_s": float("nan")},
    ],
)
def test_invalid_sampling_parameters(tmp_path: Path, kwargs: dict) -> None:
    _write_run(tmp_path, "sample", "live_blink", blink=True)
    with pytest.raises(ValueError):
        eval_far_frr.load_run(tmp_path / "sample.csv", **kwargs)


def test_main_with_sampling(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _make_results(tmp_path)
    argv = [
        "--results-dir",
        str(tmp_path),
        "--ear-threshold",
        "0.20",
        "--min-consecutive-frames",
        "2",
        "--min-blinks",
        "1",
        "--min-valid-frames",
        "3",
        "--decimate",
        "2",
        "--start-s",
        "0.1",
        "--max-seconds",
        "0.2",
    ]
    assert eval_far_frr.main(argv) == 0
    assert "FRR" in capsys.readouterr().out


@pytest.mark.parametrize("missing", ["collection_plan_60.csv", "approved_runs.csv"])
def test_evaluator_never_falls_back_to_unapproved_runs(tmp_path, missing):
    make_dataset(tmp_path)
    (tmp_path / missing).unlink()
    with pytest.raises(ValueError, match="phê duyệt"):
        eval_far_frr.load_runs(tmp_path)


def test_evaluator_preserves_approved_detection_failure(tmp_path):
    make_dataset(tmp_path)
    frames = read_csv(tmp_path / "r3.csv")
    for row in frames:
        row["n_faces"] = "0"
        row["ear_eye_33"] = row["ear_eye_362"] = ""
    write_csv(tmp_path / "r3.csv", frames)
    registry = read_csv(tmp_path / "runs.csv")
    registry[2]["frames_one_face"] = "0"
    write_csv(tmp_path / "runs.csv", registry)
    approvals = read_csv(tmp_path / "approved_runs.csv")
    approvals[2] = approval(tmp_path, "r3")
    write_csv(tmp_path / "approved_runs.csv", approvals)
    runs = eval_far_frr.load_runs(tmp_path)
    summary = eval_far_frr.summarize(runs, CONFIG, {"live_blink"}, {"spoof_print", "spoof_screen"})
    assert len(runs) == 4
    assert summary["far"] == (1, 1)
    assert summary["insufficient"] == (0, 1)


def test_cli_blocks_before_printing_rates_when_approval_missing(tmp_path, capsys):
    make_dataset(tmp_path)
    (tmp_path / "approved_runs.csv").unlink()
    with pytest.raises(SystemExit) as exc:
        eval_far_frr.main(
            [
                "--results-dir",
                str(tmp_path),
                "--ear-threshold",
                "0.2",
                "--min-consecutive-frames",
                "2",
                "--min-blinks",
                "1",
                "--min-valid-frames",
                "10",
            ]
        )
    assert exc.value.code == 2
    assert "FAR (" not in capsys.readouterr().out


def test_explicit_cohort_and_approval_paths_preserve_previous_selection_support(tmp_path, capsys):
    make_dataset(tmp_path)
    plan = tmp_path / "held_out.csv"
    approvals = tmp_path / "held_out_approvals.csv"
    write_csv(plan, [read_csv(tmp_path / "collection_plan_60.csv")[2]])
    write_csv(approvals, [approval(tmp_path, "r3")])
    runs = eval_far_frr.load_runs(tmp_path, collection_plan=plan, approvals_path=approvals)
    assert [run["run_id"] for run in runs] == ["r3"]
    args = [
        "--results-dir", str(tmp_path), "--collection-plan", str(plan),
        "--approved-runs", str(approvals), "--ear-threshold", "0.2",
        "--min-consecutive-frames", "2", "--min-blinks", "1", "--min-valid-frames", "10",
    ]  # fmt: skip
    assert eval_far_frr.main(args) == 0
    captured = capsys.readouterr()
    assert "1 lượt" in captured.err
    assert "live_blink:" not in captured.out
    plan.unlink()  # Đường dẫn chỉ định mất: không được quay về tập mặc định.
    with pytest.raises(ValueError):
        eval_far_frr.load_runs(tmp_path, collection_plan=plan, approvals_path=approvals)
