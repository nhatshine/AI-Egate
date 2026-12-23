"""Test giao thức độc lập bằng danh tính/score tổng hợp, không dùng dữ liệu sinh trắc học."""

import copy
import hashlib
import importlib.util
import io
import json
import math
import tarfile
from pathlib import Path

import pytest
from kiosk_ai.face.evaluation import (
    calibrate,
    digest,
    evaluate,
    file_sha,
    make_plan,
    metrics,
    run_pairs,
    validate_plan,
    wilson,
    write_new,
)


def images():
    return [
        {
            "path": f"I{i:02d}/{j}.jpg",
            "identity": f"I{i:02d}",
            "sha256": hashlib.sha256(f"{i}-{j}".encode()).hexdigest(),
        }
        for i in range(10)
        for j in range(5)
    ]


def plan():
    return make_plan(images(), seed=42, pairs_per_class=10)


def matched(a, b):
    return {"status": "ok", "similarity": 0.8 if a.split("/")[0] == b.split("/")[0] else 0.2}


def scores(split="calibration", pilot=False):
    result = run_pairs(plan(), split, lambda row: row["path"], matched, pilot)
    result["runtime_sha256"] = "synthetic-runtime"
    return result


def test_identity_image_and_pair_split_is_reproducible():
    p = plan()
    assert p == plan()
    assert p != make_plan(images(), seed=99, pairs_per_class=10)
    calibration = {r["identity"] for r in p["images"] if r["split"] == "calibration"}
    test = {r["identity"] for r in p["images"] if r["split"] == "test"}
    assert len(calibration) == 7 and len(test) == 3
    assert not calibration & test
    assert len({tuple(sorted((r["a"], r["b"]))) for r in p["pairs"]}) == 40


@pytest.mark.parametrize(
    "corrupt",
    [
        "identity_leak",
        "duplicate_image",
        "duplicate_hash",
        "duplicate_pair",
        "wrong_label",
        "missing_pair",
        "unsafe_path",
    ],
)
def test_plan_rejects_leaks_duplicates_or_bad_labels(corrupt):
    p = plan()
    if corrupt == "identity_leak":
        p["images"][0]["split"] = (
            "test" if p["images"][0]["split"] == "calibration" else "calibration"
        )
    elif corrupt == "duplicate_image":
        p["images"].append(p["images"][0])
    elif corrupt == "duplicate_hash":
        p["images"][1]["sha256"] = p["images"][0]["sha256"]
    elif corrupt == "duplicate_pair":
        p["pairs"].append(p["pairs"][0])
    elif corrupt == "wrong_label":
        p["pairs"][0]["label"] = "diff"
    elif corrupt == "missing_pair":
        p["pairs"].pop()
    else:
        p["images"][0]["path"] = "../secret.jpg"
    with pytest.raises(ValueError):
        validate_plan(p)


def test_insufficient_pair_capacity_is_not_silently_reduced():
    with pytest.raises(ValueError, match="Không đủ cặp"):
        make_plan(images(), pairs_per_class=1000)


def test_pilot_only_reads_twenty_calibration_pairs():
    seen = []
    p = make_plan(images(), seed=42, pairs_per_class=15)
    result = run_pairs(
        p, "calibration", lambda row: seen.append(row["split"]) or row["path"], matched, True
    )
    assert len(result["pairs"]) == 20
    assert set(seen) == {"calibration"}
    with pytest.raises(ValueError):
        run_pairs(p, "test", lambda row: None, matched, True)


@pytest.mark.parametrize("code", ["FACE_NOT_DETECTED", "MULTIPLE_FACES", "MODEL_ERROR"])
def test_all_image_errors_remain_in_attempted_denominators(code):
    def broken(row):
        raise LookupError(code)

    result = run_pairs(plan(), "calibration", broken, matched)
    report = metrics(result, 0.5)
    assert report["coverage"]["same"] == {
        "attempted": 10,
        "processed": 0,
        "errors": 10,
        "coverage": 0,
    }
    assert report["far"]["rate"] is None and report["frr"]["rate"] is None
    assert set(result["image_counts"]) == {code}


@pytest.mark.parametrize("bad_score", [math.nan, math.inf, -math.inf, True, 1.1, None])
def test_invalid_runtime_scores_are_model_errors(bad_score):
    result = run_pairs(
        plan(),
        "calibration",
        lambda row: row["path"],
        lambda a, b: {"status": "ok", "similarity": bad_score},
    )
    assert all(
        row["status"] == "ERROR" and row["errors"] == ["MODEL_ERROR"] for row in result["pairs"]
    )


def test_metrics_include_threshold_equality_and_known_confusion():
    run = {
        "pairs": [
            {"label": label, "status": status, "score": score}
            for label, status, score in [
                ("same", "OK", 0.5),
                ("same", "OK", 0.4),
                ("diff", "OK", 0.5),
                ("diff", "OK", 0.1),
                ("diff", "ERROR", None),
            ]
        ]
    }
    report = metrics(run, 0.5)
    assert report["confusion"] == {"tp": 1, "fn": 1, "fp": 1, "tn": 1}
    assert report["far"]["rate"] == 0.5 and report["frr"]["rate"] == 0.5
    assert report["coverage"]["diff"]["attempted"] == 3
    assert report["coverage"]["diff"]["processed"] == 2
    assert wilson(0, 0) is None
    assert wilson(0, 10)[1] > 0  # Không suy FAR quần thể=0 từ 0 lỗi quan sát.


@pytest.mark.parametrize(
    "bad", ["test", "pilot", "missing_pair", "duplicate_pair", "nan", "plan_changed"]
)
def test_calibration_refuses_test_or_corrupt_scores(bad):
    p, run = plan(), scores()
    if bad in {"test", "pilot"}:
        run["kind"] = bad
    elif bad == "missing_pair":
        run["pairs"].pop()
    elif bad == "duplicate_pair":
        run["pairs"].append(run["pairs"][0])
    elif bad == "nan":
        run["pairs"][0]["score"] = math.nan
    else:
        p["seed"] = 123
    with pytest.raises(ValueError):
        calibrate(run, p)


def test_full_synthetic_protocol_locks_before_test_without_rounding():
    p, cal = plan(), scores()
    for row in cal["pairs"]:
        row["score"] = 0.50004 if row["label"] == "same" else 0.5
    lock = calibrate(cal, p)
    assert 0.5 < lock["threshold"] < 0.50004
    assert lock["calibration"]["far"]["count"] == 0
    assert lock["official_threshold"] is False
    assert sum(lock["score_distributions"]["same"]["histogram_counts"]) == 10
    assert lock["score_distributions"]["diff"]["count"] == 10
    test = scores("test")
    test["lock_sha256"] = digest(lock)
    report = evaluate(test, p, lock)
    assert report["metrics"]["far"]["count"] == 0
    assert report["metrics"]["frr"]["count"] == 0
    changed = copy.deepcopy(lock)
    changed["threshold"] = 0.9
    with pytest.raises(ValueError, match="lock"):
        evaluate(test, p, changed)


def test_max_impostor_one_does_not_export_invalid_threshold():
    run = scores()
    for row in run["pairs"]:
        row["score"] = 1.0
    with pytest.raises(ValueError, match="Không có threshold"):
        calibrate(run, plan())


def test_cli_synthetic_artifacts_and_exclusive_writes(tmp_path):
    cli = get_cli()
    work = tmp_path / "independent"
    work.mkdir()
    write_new(work / "index.json", {"images": images(), "dataset": "SYNTHETIC"})
    assert (
        cli.main(["--work-dir", str(work), "prepare", "--seed", "42", "--pairs-per-class", "10"])
        == 0
    )
    p = json.loads((work / "plan.json").read_text())
    cal = run_pairs(p, "calibration", lambda row: row["path"], matched)
    cal["runtime_sha256"] = "SYNTHETIC"
    write_new(work / "calibration_scores.json", cal)
    assert cli.main(["--work-dir", str(work), "calibrate"]) == 0
    lock = json.loads((work / "threshold_lock.json").read_text())
    test = run_pairs(p, "test", lambda row: row["path"], matched)
    test.update(runtime_sha256="SYNTHETIC", lock_sha256=digest(lock))
    write_new(work / "test_scores.json", test)
    assert cli.main(["--work-dir", str(work), "evaluate"]) == 0
    before = (work / "test_report.json").read_bytes()
    with pytest.raises(SystemExit):
        cli.main(["--work-dir", str(work), "evaluate"])
    assert (work / "test_report.json").read_bytes() == before


def get_cli():
    path = Path(__file__).resolve().parents[1] / "experiments" / "face_verification.py"
    spec = importlib.util.spec_from_file_location("independent_face_cli", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_download_refuses_missing_rights_before_network(tmp_path, monkeypatch):
    cli = get_cli()
    rights = tmp_path / "rights.json"
    write_new(rights, {"dataset": "LFW", "permitted": False})
    monkeypatch.setattr(
        cli.urllib.request, "urlopen", lambda *a, **kw: pytest.fail("Không được tải")
    )
    with pytest.raises(ValueError, match="quyền"):
        cli.download_lfw(tmp_path, rights)
    assert not (tmp_path / "lfw.tgz").exists()


def test_archive_checksum_and_path_traversal_are_rejected(tmp_path):
    cli = get_cli()
    archive = tmp_path / "bad.tgz"
    with tarfile.open(archive, "w:gz") as handle:
        info = tarfile.TarInfo("../outside.txt")
        info.size = 1
        handle.addfile(info, io.BytesIO(b"x"))
    with pytest.raises(ValueError, match="checksum"):
        cli.unpack_verified(archive, tmp_path / "dataset", "0" * 64)
    with pytest.raises(ValueError, match="an toàn"):
        cli.unpack_verified(archive, tmp_path / "dataset", file_sha(archive))
    assert not (tmp_path / "outside.txt").exists()


def test_test_runtime_refuses_missing_models_or_lock_before_loading_images(tmp_path):
    pytest.importorskip("numpy")
    cli = get_cli()
    with pytest.raises(RuntimeError, match="MODEL_ERROR"):
        cli.score_runtime(plan(), tmp_path, tmp_path, tmp_path / "cache", "test", False, None)


def test_write_new_never_overwrites_existing_artifact(tmp_path):
    path = tmp_path / "lock.json"
    write_new(path, {"threshold": 0.5000000000000001})
    before = path.read_bytes()
    with pytest.raises(FileExistsError):
        write_new(path, {"threshold": 0.5})
    assert path.read_bytes() == before


def test_index_checks_synthetic_image_bytes_pixels_and_labels(tmp_path):
    pytest.importorskip("PIL")
    cli = get_cli()
    identity = tmp_path / "SYNTHETIC"
    identity.mkdir()
    # PGM 2x2 tổng hợp, không phải ảnh mặt.
    (identity / "one.pgm").write_bytes(b"P5\n2 2\n255\n\x00\x01\x02\x03")
    result = cli.index_images(tmp_path)
    assert len(result) == 1 and result[0]["identity"] == "SYNTHETIC"
    assert result[0]["width"] == result[0]["height"] == 2
    assert result[0]["sha256"] == hashlib.sha256((identity / "one.pgm").read_bytes()).hexdigest()
    (identity / "copy.pgm").write_bytes((identity / "one.pgm").read_bytes())
    with pytest.raises(ValueError, match="Trùng"):
        cli.index_images(tmp_path)


def test_workspace_cannot_target_liveness_or_trackable_repo_directory():
    cli = get_cli()
    with pytest.raises(ValueError, match="Liveness"):
        cli.private_work(cli.REPO / "ai/experiments/results/liveness")
    with pytest.raises(ValueError, match="gitignore"):
        cli.private_work(cli.REPO / "docs/face-data-must-not-be-created")
    assert not (cli.REPO / "docs/face-data-must-not-be-created").exists()


def test_serialization_error_does_not_leave_empty_lock(tmp_path):
    path = tmp_path / "lock.json"
    with pytest.raises(ValueError):
        write_new(path, {"threshold": math.nan})
    assert not path.exists()
