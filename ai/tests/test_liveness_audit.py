"""Kiểm toán chỉ dùng dữ liệu số tổng hợp, không nạp model hay ảnh."""

import builtins
import importlib.util
import io
import json
from pathlib import Path

import pytest
from kiosk_ai.liveness.audit import approved_runs, audit_dataset
from liveness_audit_fixtures import approval, make_dataset, read_csv, write_csv


def test_approved_evidence_is_read_only(tmp_path):
    make_dataset(tmp_path)
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    report = audit_dataset(tmp_path)
    assert report["analysis_ready"]
    assert report["selected_run_ids"] == ["r1", "r2", "r3", "r4"]
    assert all(r["decision"] == "NOT_EVALUATED" for r in report["runs"])
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before


def test_pilot_excluded_retakes_and_orphans_never_selected(tmp_path):
    make_dataset(tmp_path)
    plan = read_csv(tmp_path / "collection_plan_60.csv")
    write_csv(tmp_path / "collection_plan_60.csv", [plan[0], plan[2]])
    write_csv(tmp_path / "excluded_runs.csv", [{"run_id": "r2", "reason": "retake"}])
    write_csv(tmp_path / "approved_runs.csv", [approval(tmp_path, "r1"), approval(tmp_path, "r3")])
    (tmp_path / "pilot.csv").write_bytes((tmp_path / "r1.csv").read_bytes())
    report = audit_dataset(tmp_path)
    assert report["analysis_ready"]
    assert report["selected_run_ids"] == ["r1", "r3"]
    by_id = {r["run_id"]: r for r in report["runs"]}
    assert by_id["r2"]["membership"] == "EXCLUDED"
    assert by_id["r4"]["membership"] == "OUTSIDE_PLAN"
    assert "pilot" in report["orphan_frame_ids"]


@pytest.mark.parametrize(
    "missing", ["collection_plan_60.csv", "approved_runs.csv", "excluded_runs.csv"]
)
def test_done_is_not_approval_and_no_fallback(tmp_path, missing):
    make_dataset(tmp_path)
    (tmp_path / missing).unlink()
    assert not audit_dataset(tmp_path)["analysis_ready"]
    with pytest.raises(ValueError):
        approved_runs(tmp_path)


@pytest.mark.parametrize("artifact", ["frames", "capture", "registry", "plan"])
def test_changed_evidence_requires_new_review(tmp_path, artifact):
    make_dataset(tmp_path)
    if artifact == "frames":
        path = tmp_path / "r1.csv"
        path.write_text(path.read_text().replace("0.3", "0.31"))
    elif artifact == "capture":
        path = tmp_path / "r1.capture.json"
        data = json.loads(path.read_text())
        data["total_jpeg_bytes"] += 1
        path.write_text(json.dumps(data))
    else:
        path = tmp_path / ("runs.csv" if artifact == "registry" else "collection_plan_60.csv")
        rows = read_csv(path)
        rows[0]["camera" if artifact == "registry" else "notes"] = "changed"
        write_csv(path, rows)
    report = audit_dataset(tmp_path)
    assert not report["analysis_ready"]
    assert report["runs"][0]["approval"] == "STALE"


@pytest.mark.parametrize("kind", ["registry", "slot", "plan_id", "approval", "excluded"])
def test_duplicates_and_exclusion_conflicts_stop_analysis(tmp_path, kind):
    make_dataset(tmp_path)
    if kind == "excluded":
        write_csv(tmp_path / "excluded_runs.csv", [{"run_id": "r1", "reason": "bad capture"}])
    else:
        name = {
            "registry": "runs.csv",
            "slot": "collection_plan_60.csv",
            "plan_id": "collection_plan_60.csv",
            "approval": "approved_runs.csv",
        }[kind]
        rows = read_csv(tmp_path / name)
        extra = dict(rows[0])
        if kind == "plan_id":
            extra["repeat"] = "99"
        write_csv(tmp_path / name, [*rows, extra])
    report = audit_dataset(tmp_path)
    assert not report["analysis_ready"]
    assert report["selected_run_ids"] == []
    with pytest.raises(ValueError):
        approved_runs(tmp_path)


@pytest.mark.parametrize("reason", ["no_face", "multiple", "missing_ear", "nan", "inf"])
def test_detection_failures_are_kept_and_never_become_liveness_pass(tmp_path, reason):
    make_dataset(tmp_path)
    rows = read_csv(tmp_path / "r1.csv")
    for row in rows:
        if reason in {"no_face", "multiple"}:
            row["n_faces"] = "0" if reason == "no_face" else "2"
            row["ear_eye_33"] = row["ear_eye_362"] = ""
        else:
            row["ear_eye_33"] = {"missing_ear": "", "nan": "nan", "inf": "inf"}[reason]
    write_csv(tmp_path / "r1.csv", rows)
    registry = read_csv(tmp_path / "runs.csv")
    registry[0]["frames_one_face"] = str(sum(r["n_faces"] == "1" for r in rows))
    write_csv(tmp_path / "runs.csv", registry)
    approvals = read_csv(tmp_path / "approved_runs.csv")
    approvals[0] = approval(tmp_path, "r1")
    write_csv(tmp_path / "approved_runs.csv", approvals)
    report = audit_dataset(tmp_path)
    assert report["analysis_ready"]
    run = report["runs"][0]
    assert run["collection_errors"] == []
    assert run["detection"]["valid_ear_frames"] == 0
    assert run["eligible"]
    assert run["decision"] == "NOT_EVALUATED"


@pytest.mark.parametrize(
    "problem",
    [
        "timestamp",
        "frame_count",
        "jpeg_bytes",
        "resolution",
        "missing_metadata",
        "bad_json",
        "missing_csv",
    ],
)
def test_capture_or_evidence_errors_block_analysis(tmp_path, problem):
    make_dataset(tmp_path)
    meta = tmp_path / "r1.capture.json"
    if problem == "timestamp":
        rows = read_csv(tmp_path / "r1.csv")
        rows[1]["t_ms"] = rows[0]["t_ms"]
        write_csv(tmp_path / "r1.csv", rows)
    elif problem == "missing_csv":
        (tmp_path / "r1.csv").unlink()
    elif problem == "missing_metadata":
        meta.unlink()
    elif problem == "bad_json":
        meta.write_text("{broken")
    else:
        data = json.loads(meta.read_text())
        key, value = {
            "frame_count": ("jpeg_frames", 999),
            "jpeg_bytes": ("total_jpeg_bytes", 40 * 1024 * 1024),
            "resolution": ("output_resolution", [1000, 360]),
        }[problem]
        data[key] = value
        meta.write_text(json.dumps(data))
    report = audit_dataset(tmp_path)
    assert not report["analysis_ready"]
    assert report["runs"][0]["collection_errors"] or report["runs"][0]["evidence_errors"]
    assert report["runs"][0]["decision"] == "NOT_EVALUATED"


@pytest.mark.parametrize(
    "change",
    [
        {"decision": "REJECTED"},
        {"decision": "DONE"},
        {"reviewer": ""},
        {"reviewed_at": "2026-11-23"},
        {"evidence_sha256": "wrong"},
    ],
)
def test_invalid_or_rejected_approval_cannot_authorize_analysis(tmp_path, change):
    make_dataset(tmp_path)
    rows = read_csv(tmp_path / "approved_runs.csv")
    rows[0].update(change)
    write_csv(tmp_path / "approved_runs.csv", rows)
    assert not audit_dataset(tmp_path)["analysis_ready"]


def test_unsafe_path_and_symlink_never_read_external_file(tmp_path):
    make_dataset(tmp_path)
    rows = read_csv(tmp_path / "runs.csv")
    rows[0]["run_id"] = "../outside"
    write_csv(tmp_path / "runs.csv", rows)
    assert not audit_dataset(tmp_path)["analysis_ready"]
    make_dataset(tmp_path)
    (tmp_path / "r1.csv").unlink()
    (tmp_path / "r1.csv").symlink_to(tmp_path.parent / "nonexistent-secret")
    assert not audit_dataset(tmp_path)["analysis_ready"]


def test_cli_only_emits_json_and_returns_nonzero_when_unapproved(tmp_path, capsys):
    make_dataset(tmp_path)
    path = Path(__file__).resolve().parents[1] / "experiments" / "audit_liveness.py"
    spec = importlib.util.spec_from_file_location("audit_liveness", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.main(["--results-dir", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out)["analysis_ready"]
    (tmp_path / "approved_runs.csv").unlink()
    assert module.main(["--results-dir", str(tmp_path)]) == 1
    assert not json.loads(capsys.readouterr().out)["analysis_ready"]


def test_plotting_cannot_bypass_cohort_gate(tmp_path, capsys):
    from experiments.plot_liveness import cmd_plot_run, cmd_summary

    make_dataset(tmp_path)
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    assert cmd_summary(tmp_path) == 0
    assert "r1" in capsys.readouterr().out
    assert cmd_plot_run(tmp_path, "pilot", []) == 1  # Chặn trước khi nạp matplotlib/ghi hình.
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before
    (tmp_path / "approved_runs.csv").unlink()
    with pytest.raises(ValueError):
        cmd_summary(tmp_path)


def test_evaluator_uses_verified_snapshot_without_reopening_files(tmp_path, monkeypatch):
    from experiments import eval_far_frr

    make_dataset(tmp_path)
    original = eval_far_frr.approved_runs

    def change_after_audit(*args):
        result = original(*args)
        (tmp_path / "r1.csv").write_text("changed after verified snapshot")
        return result

    monkeypatch.setattr(eval_far_frr, "approved_runs", change_after_audit)
    runs = eval_far_frr.load_runs(tmp_path)
    assert len(runs[0]["n_faces"]) == 23
    assert runs[0]["ears"][0] == 0.3
    assert not audit_dataset(tmp_path)["analysis_ready"]


@pytest.mark.parametrize("bad", ["truncated", "duplicate_header", "negative_time", "nan_time"])
def test_malformed_frame_evidence_is_never_selected(tmp_path, bad):
    make_dataset(tmp_path)
    path = tmp_path / "r1.csv"
    if bad == "truncated":
        path.write_text("t_ms,n_faces,ear_eye_33,ear_eye_362,detect_ms\n0,1\n")
    elif bad == "duplicate_header":
        path.write_text("t_ms,n_faces,ear_eye_33,ear_eye_362,detect_ms,t_ms\n0,1,.3,.3,1,0\n")
    else:
        rows = read_csv(path)
        rows[0]["t_ms"] = "-1" if bad == "negative_time" else "nan"
        write_csv(path, rows)
    assert not audit_dataset(tmp_path)["analysis_ready"]


def test_quoted_multiline_notes_remain_bound_to_approval(tmp_path):
    make_dataset(tmp_path)
    plan = read_csv(tmp_path / "collection_plan_60.csv")
    plan[0]["notes"] = "dòng một\ndòng hai"
    write_csv(tmp_path / "collection_plan_60.csv", plan)
    approvals = read_csv(tmp_path / "approved_runs.csv")
    approvals[0] = approval(tmp_path, "r1")
    write_csv(tmp_path / "approved_runs.csv", approvals)
    assert audit_dataset(tmp_path)["analysis_ready"]


def test_identical_frame_copy_under_another_id_is_not_independent_evidence(tmp_path):
    make_dataset(tmp_path)
    (tmp_path / "r4.csv").write_bytes((tmp_path / "r1.csv").read_bytes())
    rows = read_csv(tmp_path / "approved_runs.csv")
    rows[3] = approval(tmp_path, "r4")
    write_csv(tmp_path / "approved_runs.csv", rows)
    report = audit_dataset(tmp_path)
    assert "DUPLICATE_OFFICIAL_FRAME_CONTENT" in report["errors"]
    assert ["r1", "r4"] in report["duplicate_frame_groups"]
    assert report["selected_run_ids"] == []


def test_missing_metadata_does_not_hide_detection_statistics(tmp_path):
    make_dataset(tmp_path)
    (tmp_path / "r1.capture.json").unlink()
    report = audit_dataset(tmp_path)
    assert report["runs"][0]["evidence_errors"]
    assert report["runs"][0]["detection"]["valid_ear_frames"] == 23


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"run_id": ""}, "INVALID_DONE_RUN_ID"),
        ({"run_id": "unknown"}, "DONE_MISSING_REGISTRY"),
        ({"status": "BROKEN"}, "INVALID_PLAN_STATUS"),
        ({"status": "PENDING"}, "PENDING_HAS_RUN_ID"),
        ({"repeat": "0"}, "INVALID_PLAN_SLOT"),
        ({"participant": "P99"}, "PLAN_REGISTRY_MISMATCH"),
        ({"scenario": "eyes_closed"}, "PLAN_REGISTRY_MISMATCH"),
    ],
)
def test_invalid_plan_slots_from_previous_cohort_draft_still_block(tmp_path, change, expected):
    make_dataset(tmp_path)
    plan = read_csv(tmp_path / "collection_plan_60.csv")
    plan[0].update(change)
    write_csv(tmp_path / "collection_plan_60.csv", plan)
    report = audit_dataset(tmp_path)
    codes = report["errors"] + [code for run in report["runs"] for code in run["collection_errors"]]
    assert any(code.startswith(expected) for code in codes)
    assert not report["analysis_ready"]
    assert report["selected_run_ids"] == []


def test_audit_never_opens_input_for_write_or_mutates_paths(tmp_path, monkeypatch):
    make_dataset(tmp_path)
    original_io_open, original_open = io.open, builtins.open

    def read_only(opener):
        def checked(path, mode="r", *args, **kwargs):
            assert not any(flag in mode for flag in "wax+"), "Audit thử mở tệp để ghi"
            return opener(path, mode, *args, **kwargs)

        return checked

    def forbidden(*args, **kwargs):
        pytest.fail("Audit thử thay đổi tệp hoặc thư mục")

    with monkeypatch.context() as patch:
        patch.setattr(io, "open", read_only(original_io_open))
        patch.setattr(builtins, "open", read_only(original_open))
        for name in ("write_text", "write_bytes", "unlink", "rename", "replace", "mkdir", "rmdir"):
            patch.setattr(Path, name, forbidden)
        assert audit_dataset(tmp_path)["analysis_ready"]
