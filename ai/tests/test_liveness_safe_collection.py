"""Bảo vệ collector bằng file số giả; không camera, không model thật."""

import csv
import json
from pathlib import Path

import pytest
from experiments import eval_liveness as cli


@pytest.fixture
def env(tmp_path, monkeypatch):
    # /tmp có thể là Git repo của môi trường; mô phỏng temp root ngoài Git,
    # vẫn kiểm .git trong output/parent do từng test tạo.
    git_directory = cli.git_directory
    monkeypatch.setattr(cli, "git_directory", lambda p: p != Path("/tmp") and git_directory(p))
    history = tmp_path / "history"
    history.mkdir()
    (history / "runs.csv").write_text("run_id\nold_run\n")
    monkeypatch.setattr(cli, "RESULTS_DIR", history)
    model = tmp_path / "fake.task"
    model.write_bytes(b"SYNTHETIC-NOT-A-MODEL")
    args = [
        "--participant",
        "P05",
        "--scenario",
        "spoof_print",
        "--distance-cm",
        "50",
        "--duration-s",
        "4",
        "--frontend-like",
        "--countdown-s",
        "0",
        "--model",
        str(model),
        "--output-dir",
        str(tmp_path / "new"),
    ]
    monkeypatch.setattr(cli, "record_frontend_like", lambda *a: pytest.fail("Camera must not open"))
    monkeypatch.setattr(cli, "record", lambda *a: pytest.fail("Camera must not open"))
    return tmp_path, history, model, args


def test_output_required(env):
    with pytest.raises(SystemExit) as err:
        cli.main(env[3][:-2])
    assert err.value.code == 2


def test_official_capture_protocol_required_before_camera(env):
    args = [value for value in env[3] if value != "--frontend-like"]
    with pytest.raises(SystemExit) as err:
        cli.main(args)
    assert err.value.code == 2


def test_dry_run_is_read_only_and_does_not_open_camera(env, capsys):
    root, _history, model, args = env
    before = {str(f): f.read_bytes() for f in root.rglob("*") if f.is_file()}
    assert cli.main(args + ["--dry-run"]) == 0
    assert not (root / "new").exists()
    assert before == {str(f): f.read_bytes() for f in root.rglob("*") if f.is_file()}
    record = json.loads(capsys.readouterr().out)
    assert record["preflight"] == "ok" and record["model_sha256"] == cli.sha256_file(model)


@pytest.mark.parametrize(
    "target",
    [
        "history",
        "child",
        "existing",
        "repository",
        "other_git",
        "symlink",
        "parent_symlink",
        "parent_missing",
    ],
)
def test_paths_are_rejected_before_camera(env, target):
    root, history, _model, args = env
    output = history
    if target == "child":
        output = history / "new"
    elif target == "existing":
        output = root / "existing"
        output.mkdir()
        (output / "runs.csv").write_bytes(b"KEEP-EXACTLY")
    elif target == "repository":
        output = cli.REPO_ROOT / "data/private/new-collection"
    elif target == "other_git":
        parent = root / "other"
        parent.mkdir()
        (parent / ".git").write_text("gitdir: elsewhere")
        output = parent / "new"
    elif target in {"symlink", "parent_symlink"}:
        link = root / "link"
        link.symlink_to(history, target_is_directory=True)
        output = link if target == "symlink" else link / "new"
    elif target == "parent_missing":
        output = root / "missing/new"
    before = {str(f): f.read_bytes() for f in history.rglob("*") if f.is_file()}
    args[-1] = str(output)
    assert cli.main(args) == 3
    assert before == {str(f): f.read_bytes() for f in history.rglob("*") if f.is_file()}


def test_historical_run_id_conflict(env):
    with pytest.raises(FileExistsError):
        cli.preflight_output(env[0] / "new", "old_run")


@pytest.mark.parametrize("suffix", [".csv", ".capture.json"])
def test_conflict_with_unregistered_historical_artifact(env, suffix):
    (env[1] / ("orphan" + suffix)).write_bytes(b"KEEP")
    with pytest.raises(FileExistsError):
        cli.preflight_output(env[0] / "new", "orphan")


def test_exclusive_writers_never_append_or_follow_symlink(tmp_path):
    f = tmp_path / "runs.csv"
    cli.write_run(f, dict.fromkeys(cli.RUN_COLUMNS, "synthetic"))
    before = f.read_bytes()
    with pytest.raises(FileExistsError):
        cli.write_run(f, dict.fromkeys(cli.RUN_COLUMNS, "new"))
    assert f.read_bytes() == before and f.stat().st_mode & 0o777 == 0o600
    link = tmp_path / "link.csv"
    link.symlink_to(f)
    with pytest.raises(FileExistsError):
        cli.write_frames(link, [])
    assert f.read_bytes() == before


def test_directory_race_never_opens_camera(env, monkeypatch):
    original = cli.preflight_output

    def race(*args):
        output = original(*args)
        output.mkdir()
        (output / "runs.csv").write_bytes(b"RACE-KEEP")
        return output

    monkeypatch.setattr(cli, "preflight_output", race)
    assert cli.main(env[3]) == 1
    assert (env[0] / "new/runs.csv").read_bytes() == b"RACE-KEEP"


def test_incomplete_capture_preserved_not_reused(env, monkeypatch):
    monkeypatch.setattr(cli, "record_frontend_like", lambda *a: ([], (0, 0), {}))
    assert cli.main(env[3]) == 1
    assert (env[0] / "new").is_dir()
    assert not (env[0] / "new/collection_receipt.json").exists()
    assert cli.main(env[3]) == 3


def test_capture_error_preserves_history_and_has_no_completion_receipt(env, monkeypatch):
    def fail(*a):
        raise RuntimeError("SYNTHETIC CAMERA FAILURE")

    monkeypatch.setattr(cli, "record_frontend_like", fail)
    assert cli.main(env[3]) == 1
    assert (env[1] / "runs.csv").read_text() == "run_id\nold_run\n"
    assert not (env[0] / "new/collection_receipt.json").exists()


def test_template_contains_no_approvals():
    path = Path(__file__).resolve().parents[2] / "docs/testing/templates/approved_runs.csv.example"
    with path.open() as stream:
        reader = csv.DictReader(stream)
        assert set(reader.fieldnames) == {
            "run_id",
            "decision",
            "reviewer",
            "reviewed_at",
            "evidence_sha256",
        }
        assert list(reader) == []


def test_git_directory_check_is_not_mocked_in_production(tmp_path):
    # Gọi implementation thật, không fixture env bỏ qua /tmp/.git.
    assert not cli.git_directory(tmp_path)
    (tmp_path / ".git").mkdir()
    assert cli.git_directory(tmp_path)


def test_metadata_io_failure_preserves_partial_files(env, monkeypatch):
    root, history, _model, args = env
    rows = [{"t_ms": 0, "n_faces": 1, "ear_eye_33": 0.3, "ear_eye_362": 0.3, "detect_ms": 1}]
    monkeypatch.setattr(cli, "record_frontend_like", lambda *a: (rows, (640, 360), {}))
    original = cli.private_new_file

    def fail(path):
        if path.name.endswith(".capture.json"):
            raise OSError("SYNTHETIC IO FAILURE")
        return original(path)

    monkeypatch.setattr(cli, "private_new_file", fail)
    assert cli.main(args) == 1
    assert list((root / "new").glob("P05_*.csv"))
    assert not (root / "new/collection_receipt.json").exists()
    assert (history / "runs.csv").read_text() == "run_id\nold_run\n"


def test_model_changed_during_capture_never_written(env, monkeypatch):
    root, _history, model, args = env

    def changed(*a):
        model.write_bytes(b"SYNTHETIC-DIFFERENT-MODEL")
        return [{"n_faces": 1}], (640, 360), {}

    monkeypatch.setattr(cli, "record_frontend_like", changed)
    assert cli.main(args) == 1
    assert list((root / "new").iterdir()) == []
