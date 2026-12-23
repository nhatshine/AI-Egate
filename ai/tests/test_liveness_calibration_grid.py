"""Chỉ synthetic: chữ ký/approval test không là phê duyệt dữ liệu thật."""

import copy
import json
from pathlib import Path

import pytest
from experiments import liveness_calibration_grid as grid
from liveness_audit_fixtures import make_dataset, read_csv, write_csv


@pytest.fixture
def env(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    make_dataset(data)
    git = grid.git_directory
    monkeypatch.setattr(grid, "git_directory", lambda p: p != Path("/tmp") and git(p))
    approvals = data / "approved_runs.csv"
    protocol = {
        "status": "APPROVED",
        "purpose": "LIVENESS_CALIBRATION",
        "grid": copy.deepcopy(grid.GRID),
        "selection_rule": grid.RULE,
        "code_fingerprint": grid.code_fingerprint(),
        "calibration_run_ids": ["r1", "r2", "r3", "r4"],
        "capture_model_sha256": "a" * 64,
        "data_owner_confirmation": {
            "confirmed": True,
            "actor": "TEST_OWNER",
            "confirmed_at": "2026-11-26T00:00:00+07:00",
            "evidence_ref": "SYNTHETIC_ONLY",
        },
        "independent_reviewer_confirmation": {
            "confirmed": True,
            "actor": "TEST_REVIEWER",
            "confirmed_at": "2026-11-26T00:00:00+07:00",
            "evidence_ref": "SYNTHETIC_ONLY",
        },
        "holdout_not_used_for_tuning_confirmed": True,
        "candidate_selection_approved": False,
    }
    path = tmp_path / "protocol.json"

    def seal():
        protocol["inputs_sha256"] = {p.name: grid.digest(p.read_bytes()) for p in data.iterdir()}
        protocol["inputs_sha256"]["approval_manifest"] = grid.digest(approvals.read_bytes())
        path.write_text(json.dumps(protocol))
        return grid.digest(path.read_bytes())

    def run(select=False):
        return grid.run(
            data, approvals, path, grid.digest(path.read_bytes()), tmp_path / "output.json", select
        )

    seal()
    return data, approvals, protocol, path, seal, run


def series(rid, scenario, ears):
    return {
        "run_id": rid,
        "participant": "P01",
        "scenario": scenario,
        "samples": [{"n_faces": 0 if e is None else 1, "ear": e} for e in ears],
    }


def test_exactly_40_and_no_automatic_candidate(env):
    report = env[-1]()
    assert len(report["configurations"]) == 40
    assert len({grid.canonical(r["parameters"]) for r in report["configurations"]}) == 40
    assert report["candidate_recommendation"] is None
    assert report["official_candidate_locked"] is False
    assert all(len(r["runs"]) == 4 for r in report["configurations"])


def test_status_denominators_and_separate_scenarios():
    runs = [
        series("a", "live_blink", [0.3] * 10 + [0.05] * 3 + [0.3] * 10),
        series("b", "spoof_print", [0.3] * 24),
        series("c", "spoof_screen", [None] * 24),
        series("d", "eyes_closed", [0.05] * 24),
    ]
    config = {
        "ear_threshold": 0.123456789,
        "min_consecutive_frames": 2,
        "min_blinks": 1,
        "min_valid_frames": 20,
    }
    report = grid.evaluate_grid(runs, [config])[0]
    assert report["parameters"]["ear_threshold"] == 0.123456789
    assert json.loads(json.dumps(report))["parameters"] == config
    assert [r["status"] for r in report["runs"]] == ["pass", "fail", "insufficient_data", "fail"]
    assert report["overall"]["coverage"] == 0.75
    assert report["spoof"]["total"] == 2 and report["spoof"]["fail"] == 1
    assert report["spoof"]["rejection_all_runs"] == 0.5  # not100% blocked
    assert report["spoof"]["acceptance_decided_only"] == 0
    assert report["by_scenario"]["spoof_screen"]["coverage"] == 0
    assert report["runs"][2]["valid_frames"] == 0 and report["runs"][2]["total_frames"] == 24


def test_coverage_regression_and_tie_breaking():
    runs = [series("live", "live_natural", [0.3] * 25), series("spoof", "spoof_print", [0.3] * 25)]
    result = grid.evaluate_grid(runs)
    ranked = grid.rank_candidates(list(reversed(result)))
    assert all(r["parameters"]["min_valid_frames"] == 20 for r in ranked)
    assert all(
        r["new_insufficient_run_ids"] == ["live", "spoof"]
        for r in result
        if r["parameters"]["min_valid_frames"] == 60
    )
    assert ranked[0]["parameters"] == {
        "ear_threshold": 0.12,
        "min_consecutive_frames": 2,
        "min_blinks": 1,
        "min_valid_frames": 20,
    }


@pytest.mark.parametrize(
    "problem",
    [
        "missing",
        "malformed",
        "pending",
        "rejected",
        "fingerprint",
        "plan_pending",
        "signature",
        "holdout",
        "protocol_hash",
        "code",
        "grid",
    ],
)
def test_fail_closed(env, problem):
    data, approvals, protocol, path, seal, run = env
    if problem == "missing":
        approvals.unlink()
    elif problem == "malformed":
        approvals.write_text("broken\n")
    elif problem in {"pending", "rejected"}:
        rows = read_csv(approvals)
        rows[0]["decision"] = problem.upper()
        write_csv(approvals, rows)
    elif problem == "fingerprint":
        rows = read_csv(approvals)
        rows[0]["evidence_sha256"] = "0" * 64
        write_csv(approvals, rows)
    elif problem == "plan_pending":
        rows = read_csv(data / "collection_plan_60.csv")
        rows[0]["status"] = "PENDING"
        rows[0]["run_id"] = ""
        write_csv(data / "collection_plan_60.csv", rows)
    elif problem == "signature":
        protocol["independent_reviewer_confirmation"]["evidence_ref"] = ""
    elif problem == "holdout":
        protocol["holdout_not_used_for_tuning_confirmed"] = False
    elif problem == "code":
        protocol["code_fingerprint"] = "0" * 64
    elif problem == "grid":
        protocol["grid"]["ear_threshold"] = [0.5]
    if problem not in {"missing", "protocol_hash"}:
        seal()
    if problem == "protocol_hash":
        with pytest.raises(ValueError):
            grid.run(data, approvals, path, "0" * 64, data.parent / "output.json")
    else:
        with pytest.raises((ValueError, OSError, KeyError, TypeError)):
            run()
    assert not (data.parent / "output.json").exists()


def test_holdout_guard_precedes_any_frame_or_capture_read(env, monkeypatch):
    data, _, _, _, seal, run = env
    rows = read_csv(data / "runs.csv")
    rows[0]["participant"] = "P05"
    write_csv(data / "runs.csv", rows)
    seal()
    original = Path.read_bytes

    def guarded(path):
        if path.name.endswith(".capture.json") or path.name in {
            "r1.csv",
            "r2.csv",
            "r3.csv",
            "r4.csv",
        }:
            pytest.fail("Must reject before frame/JSON read")
        return original(path)

    monkeypatch.setattr(Path, "read_bytes", guarded)
    with pytest.raises(ValueError):
        run()


def test_orphan_holdout_not_opened(env, monkeypatch):
    data, _, _, _, _, run = env
    holdout = data / "P06_spoof_screen.capture.json"
    holdout.write_text("DO_NOT_READ")
    original = Path.read_bytes

    def guarded(path):
        if path == holdout:
            pytest.fail("Holdout opened")
        return original(path)

    monkeypatch.setattr(Path, "read_bytes", guarded)
    with pytest.raises(ValueError):
        run()


def test_selection_requires_explicit_approval(env):
    with pytest.raises(ValueError):
        env[-1](True)
    env[2]["candidate_selection_approved"] = True
    env[-2]()
    report = env[-1](True)
    assert report["candidate_recommendation"] is not None
    assert report["official_candidate_locked"] is False


def test_output_no_overwrite_and_no_binary(env):
    report = env[-1]()
    path = env[0].parent / "output.json"
    raw = path.read_bytes()
    with pytest.raises(ValueError):
        env[-1]()
    assert path.read_bytes() == raw and json.loads(raw) == report
    assert path.stat().st_mode & 0o777 == 0o600
    with pytest.raises(ValueError):
        grid.run(env[0], env[1], env[3], grid.digest(env[3].read_bytes()), path.with_suffix(".mp4"))


def test_change_during_grid_never_publishes(env, monkeypatch):
    original = grid.evaluate_grid

    def changed(runs):
        result = original(runs)
        (env[0] / "r1.csv").write_text("changed")
        return result

    monkeypatch.setattr(grid, "evaluate_grid", changed)
    with pytest.raises(ValueError):
        env[-1]()
    assert not (env[0].parent / "output.json").exists()


@pytest.mark.parametrize("priority", ["spoof", "closed", "live"])
def test_selection_priorities_precede_tuple_tie_break(priority):
    base = grid.evaluate_grid([series("x", "live_blink", [0.3] * 60)])[0]
    better = copy.deepcopy(base)
    worse = copy.deepcopy(base)
    better["parameters"]["ear_threshold"] = 0.20
    # A better metric must beat the lexicographically smaller configuration.
    if priority == "spoof":
        worse["spoof"]["pass"] = 1
    elif priority == "closed":
        worse["by_scenario"]["eyes_closed"]["pass"] = 1
    else:
        worse["live"]["fail"] += 1
    assert grid.rank_candidates([worse, better])[0] is better


def test_symlink_and_pending_protocol_rejected(env):
    data, approvals, protocol, path, seal, run = env
    protocol["status"] = "PROPOSED"
    seal()
    with pytest.raises(ValueError):
        run()
    protocol["status"] = "APPROVED"
    seal()
    link = data.parent / "link"
    link.symlink_to(data, target_is_directory=True)
    with pytest.raises(ValueError):
        grid.load_approved_workspace(link, approvals, path, grid.digest(path.read_bytes()))


def test_system_error_is_not_a_fail_or_success_report(env, monkeypatch):
    def fail(*args):
        raise RuntimeError("synthetic model/system error")

    monkeypatch.setattr(grid, "evaluate_ear_series", fail)
    with pytest.raises(RuntimeError):
        env[-1]()
    assert not (env[0].parent / "output.json").exists()


def test_change_just_before_publication_is_not_published(env, monkeypatch):
    original = grid.tempfile.mkstemp

    def changed(*args, **kwargs):
        value = original(*args, **kwargs)
        env[3].write_text("{}")
        return value

    monkeypatch.setattr(grid.tempfile, "mkstemp", changed)
    with pytest.raises(ValueError):
        env[-1]()
    assert not (env[0].parent / "output.json").exists()


@pytest.mark.parametrize("invalid", [[], None, "invalid"])
def test_invalid_protocol_type_fails_cleanly(env, invalid, capsys):
    env[3].write_text(json.dumps(invalid))
    assert (
        grid.main(
            [
                "--results-dir",
                str(env[0]),
                "--approved-runs",
                str(env[1]),
                "--protocol",
                str(env[3]),
                "--protocol-sha256",
                grid.digest(env[3].read_bytes()),
                "--output",
                str(env[0].parent / "output.json"),
            ]
        )
        == 1
    )
    assert "Traceback" not in capsys.readouterr().err


def test_signoff_object_and_input_hash_are_required(env):
    env[2]["independent_reviewer_confirmation"] = []
    env[-2]()
    with pytest.raises(TypeError):
        env[-1]()
    env[2]["independent_reviewer_confirmation"] = {
        "confirmed": True,
        "actor": "TEST_REVIEWER",
        "confirmed_at": "2026-11-26T00:00:00+07:00",
        "evidence_ref": "TEST_ONLY",
    }
    env[-2]()
    (env[0] / "r1.csv").write_text("SYNTHETIC_CHANGED")
    with pytest.raises(ValueError, match="Fingerprint"):
        env[-1]()
