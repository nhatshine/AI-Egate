"""Synthetic only: no real holdout, model artifact or human approval is used."""

import copy
import csv
import io
import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from experiments import liveness_holdout_evaluation as wrapper
from liveness_audit_fixtures import approval, write_csv


def put(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")
    return {"path": str(path), "sha256": wrapper.digest(path.read_bytes())}


@pytest.fixture
def case(tmp_path, monkeypatch):
    # A pre-existing unrelated /tmp/.git belongs to another local test session.
    # Isolate that environmental marker only; keep all real per-test Git guards.
    original_git = wrapper.git_directory
    monkeypatch.setattr(wrapper, "git_directory", lambda p: p != Path("/tmp") and original_git(p))
    root = tmp_path / "synthetic"
    root.mkdir()
    model = root / "synthetic-model.bin"
    model.write_bytes(b"NOT_A_MODEL_SYNTHETIC_ONLY")
    model_hash = wrapper.digest(model.read_bytes())
    calibration = put(root / "synthetic-calibration.json", {"purpose": "SYNTHETIC_ONLY"})
    lock = put(
        root / "lock.json",
        {
            "candidate_id": 25,
            "parameters": wrapper.PARAMETERS,
            "official_candidate_locked": True,
            "lock_scope": "EVALUATION_CANDIDATE_ONLY",
            "signed_protocol": {"H_final": calibration["sha256"]},
            "provenance": {
                "code_fingerprint": wrapper.code_fingerprint(),
                "model_binary_sha256": model_hash,
            },
        },
    )
    registry, plan, rows, hashes = [], [], [], {}
    for index, (slot, (participant, scenario)) in enumerate(wrapper.SLOTS.items()):
        rid = "synthetic_" + slot
        directory = root / slot
        directory.mkdir()
        frames = [
            {
                "t_ms": i * 33 + index / 100,
                "n_faces": 1,
                "ear_eye_33": 0.3,
                "ear_eye_362": 0.3,
                "detect_ms": 1,
            }
            for i in range(24)
        ]
        write_csv(directory / (rid + ".csv"), frames)
        duration = 24 * 0.033
        put(
            directory / (rid + ".capture.json"),
            {
                "mode": "frontend_like",
                "capture_duration_s": duration,
                "capture_fps": round(24 / duration, 2),
                "source_resolutions": [[1280, 720]],
                "output_resolution": [640, 360],
                "jpeg_quality": 80,
                "jpeg_frames": 24,
                "total_jpeg_bytes": 10000,
                "timestamps": "measured_at_capture",
            },
        )
        reg = {
            "run_id": rid,
            "participant": participant,
            "scenario": scenario,
            "lighting": "normal",
            "distance_cm": 50,
            "camera": 0,
            "width": 640,
            "height": 360,
            "duration_s": duration,
            "frames": 24,
            "frames_one_face": 24,
            "started_utc": "2026-01-01T00:00:00+00:00",
            "git_commit": "abcdef1",
            "model_sha256": model_hash,
        }
        registry.append(reg)
        write_csv(directory / "runs.csv", [reg])
        plan.append(
            {
                "participant": participant,
                "scenario": scenario,
                "repeat": index + 1,
                "status": "DONE",
                "run_id": rid,
            }
        )
        put(
            directory / "collection_receipt.json",
            {
                "run_id": rid,
                "approval": "NOT_REVIEWED",
                "files_sha256": {
                    name: wrapper.digest((directory / name).read_bytes())
                    for name in [rid + ".csv", rid + ".capture.json", "runs.csv"]
                },
            },
        )
        files = {
            p.name: {"path": str(p), "sha256": wrapper.digest(p.read_bytes())}
            for p in directory.iterdir()
        }
        hashes.update({s["path"]: s["sha256"] for s in files.values()})
        rows.append(
            {
                "slot": slot,
                "run_id": rid,
                "participant": participant,
                "scenario": scenario,
                "source_directory": str(directory),
                "files": files,
            }
        )
    # Reviewer plan/evidence matches the exact native aggregated snapshot, not real approvals.
    review = root / "synthetic-review-view"
    review.mkdir()
    write_csv(review / "runs.csv", registry)
    write_csv(review / "collection_plan_60.csv", plan)
    for row in rows:
        for suffix in [".csv", ".capture.json"]:
            p = Path(row["source_directory"]) / (row["run_id"] + suffix)
            (review / p.name).write_bytes(p.read_bytes())
    approvals = [approval(review, row["run_id"]) for row in rows]
    for row in approvals:
        row["reviewer"] = "HoangAnhAn04"
    write_csv(root / "approvals.csv", approvals)
    manifest = put(
        root / "manifest.json",
        {"purpose": "SYNTHETIC_ONLY", "runs": rows, "input_files_sha256": hashes},
    )
    reviews = {}
    for kind in wrapper.REVIEW_KINDS:
        reviews[kind] = put(
            root / (kind + ".json"),
            {
                "kind": kind,
                "scope": wrapper.REVIEW_SCOPES[kind],
                "decision": "APPROVED",
                "reviewer": "HoangAnhAn04",
                "test_manifest_sha256": manifest["sha256"],
                "run_ids": [r["run_id"] for r in rows],
                "reviewed_at": "2026-01-01T00:00:00+00:00",
                "evidence_ref": "SYNTHETIC_ONLY",
            },
        )
    approvals_spec = {
        "path": str(root / "approvals.csv"),
        "sha256": wrapper.digest((root / "approvals.csv").read_bytes()),
    }
    protocol_data = {
        "schema_version": wrapper.SCHEMA_VERSION,
        "purpose": "LIVENESS_HOLDOUT_TEST",
        "status": "APPROVED",
        "candidate_lock_sha256": lock["sha256"],
        "test_manifest_sha256": manifest["sha256"],
        "parameters": wrapper.PARAMETERS,
        "full_csv": True,
        "wrapper_sha256": wrapper.digest(Path(wrapper.__file__).read_bytes()),
        "calibration_protocol": calibration,
        "code_fingerprint": wrapper.code_fingerprint(),
        "model_path": str(model),
        "reviewer": "HoangAnhAn04",
        "executor": "trannam1084",
        "reviews": reviews,
        "plan": {
            "path": str(review / "collection_plan_60.csv"),
            "sha256": wrapper.digest((review / "collection_plan_60.csv").read_bytes()),
        },
    }
    args = {
        "protocol_path": root / "protocol.json",
        "lock_path": Path(lock["path"]),
        "lock_sha256": lock["sha256"],
        "manifest_path": Path(manifest["path"]),
        "manifest_sha256": manifest["sha256"],
        "authorization": {},
    }

    def seal():
        args["protocol_sha256"] = put(args["protocol_path"], protocol_data)["sha256"]
        for scope in ["EVIDENCE_PREPARATION_ONLY", "NATIVE_AUDIT_ONLY", "SCORING_ONLY"]:
            path = root / (scope + ".json")
            data = json.loads(path.read_text()) if path.exists() else {}
            data.update(
                {
                    "scope": scope,
                    "authorized": True,
                    "reviewer": "HoangAnhAn04",
                    "executor": "trannam1084",
                    "protocol_sha256": args["protocol_sha256"],
                    "candidate_lock_sha256": args["lock_sha256"],
                    "test_manifest_sha256": args["manifest_sha256"],
                    "authorized_at": datetime.now(UTC).isoformat(),
                    "evidence_ref": "SYNTHETIC_ONLY",
                }
            )
            args["authorization"][scope] = put(path, data)

    seal()
    prep_output = tmp_path / "initial-preparation"
    prep_receipt = wrapper.execute(prep_output, mode="prepare", **args)
    assert prep_receipt["status"] == "EVIDENCE_PREPARED_NOT_APPROVED"
    prepared = put(
        root / "prepared-reference.json",
        json.loads((prep_output / "native-evidence.json").read_text()),
    )
    # All approvals here are manufactured SYNTHETIC test fixtures, never human evidence.
    native_review = put(
        root / "native-evidence-review.json",
        {
            "kind": "NATIVE_EVIDENCE_APPROVAL",
            "decision": "APPROVED",
            "reviewer": "HoangAnhAn04",
            "binding": prep_receipt["binding"],
            "reviewed_at": datetime.now(UTC).isoformat(),
            "evidence_ref": "SYNTHETIC_ONLY",
            "native_evidence_sha256": prepared["sha256"],
            "approved_runs_sha256": approvals_spec["sha256"],
        },
    )
    native_path = Path(args["authorization"]["NATIVE_AUDIT_ONLY"]["path"])
    native_grant = json.loads(native_path.read_text())
    native_grant.update(
        native_evidence=prepared,
        native_evidence_review=native_review,
        approvals=approvals_spec,
        preparation_authorization=args["authorization"]["EVIDENCE_PREPARATION_ONLY"],
    )
    args["authorization"]["NATIVE_AUDIT_ONLY"] = put(native_path, native_grant)
    audit_output = tmp_path / "initial-audit"
    audit_receipt = wrapper.execute(audit_output, mode="audit", **args)
    assert audit_receipt["status"] == "NATIVE_AUDIT_PASS_NOT_SCORED"

    def bind_receipt(data=None, approved=True):
        record = data if data is not None else audit_receipt
        receipt_spec = put(root / "prior-audit-receipt.json", record)
        receipt_review = put(
            root / "audit-receipt-review.json",
            {
                "kind": "NATIVE_AUDIT_RECEIPT_APPROVAL",
                "decision": "APPROVED" if approved else "PENDING",
                "reviewer": "HoangAnhAn04",
                "binding": audit_receipt["binding"],
                "native_lineage": audit_receipt["native_lineage"],
                "audit_receipt_sha256": receipt_spec["sha256"],
                "reviewed_at": datetime.now(UTC).isoformat(),
                "evidence_ref": "SYNTHETIC_ONLY",
            },
        )
        path = Path(args["authorization"]["SCORING_ONLY"]["path"])
        grant = json.loads(path.read_text())
        grant.update(
            audit_receipt=receipt_spec,
            audit_receipt_review=receipt_review,
            authorized_at=datetime.now(UTC).isoformat(),
        )
        args["authorization"]["SCORING_ONLY"] = put(path, grant)

    bind_receipt()
    return SimpleNamespace(
        args=args,
        root=root,
        output=tmp_path / "output",
        rows=rows,
        protocol=protocol_data,
        seal=seal,
        model=model,
        prepared=prepared,
        preparation_output=prep_output,
        audit_receipt=audit_receipt,
        audit_output=audit_output,
        bind_receipt=bind_receipt,
        approvals_spec=approvals_spec,
    )


def read_result(case):
    return json.loads((case.output / "results.json").read_text())


def outcome(status, code):
    return SimpleNamespace(
        status=SimpleNamespace(value=status), error_code=SimpleNamespace(value=code)
    )


def spies(monkeypatch):
    native = Mock(wraps=wrapper.audit_dataset)
    scorer = Mock(wraps=wrapper.evaluate_ear_series)
    monkeypatch.setattr(wrapper, "audit_dataset", native)
    monkeypatch.setattr(wrapper, "evaluate_ear_series", scorer)
    return native, scorer


def test_real_native_audit_and_production_checker_synthetic_only(case):
    receipt = wrapper.execute(case.output, mode="score", **case.args)
    assert receipt["status"] == "SUCCESS"
    assert receipt["native_audit_calls"] == 0 and receipt["scorer_calls"] == 10
    result = read_result(case)
    assert len(result["records"]) == 10
    assert result["overall"]["blocked"] == 10 and result["overall"]["KPI_met"] is True
    assert result["overall"]["live_FRR"] is None


def test_native_audit_only_never_scores(case, monkeypatch):
    native, scorer = spies(monkeypatch)
    case.args["authorization"].pop("SCORING_ONLY")
    receipt = wrapper.execute(case.output, mode="audit", **case.args)
    assert receipt["status"] == "NATIVE_AUDIT_PASS_NOT_SCORED"
    assert native.call_count == 1 and scorer.call_count == 0
    assert not (case.output / "results.json").exists()


@pytest.mark.parametrize("scope", ["NATIVE_AUDIT_ONLY", "SCORING_ONLY"])
@pytest.mark.parametrize("failure", ["missing", "wrong_gate", "unauthorized", "wrong_protocol"])
def test_authorizations_are_separate(case, monkeypatch, scope, failure):
    native, scorer = spies(monkeypatch)
    spec = case.args["authorization"][scope]
    if failure == "missing":
        case.args["authorization"].pop(scope)
    else:
        data = json.loads(Path(spec["path"]).read_text())
        if failure == "wrong_gate":
            data["scope"] = "SCORING_ONLY" if scope == "NATIVE_AUDIT_ONLY" else "NATIVE_AUDIT_ONLY"
        elif failure == "unauthorized":
            data["authorized"] = False
        else:
            data["protocol_sha256"] = "0" * 64
        case.args["authorization"][scope] = put(Path(spec["path"]), data)
    receipt = wrapper.execute(case.output, mode="score", **case.args)
    assert receipt["status"] == "BLOCKED"
    assert native.call_count == scorer.call_count == 0


@pytest.mark.parametrize("field", ["lock_sha256", "manifest_sha256", "protocol_sha256"])
def test_bad_pins_block_before_audit(case, monkeypatch, field):
    native, scorer = spies(monkeypatch)
    case.args[field] = "0" * 64
    assert wrapper.execute(case.output, mode="score", **case.args)["status"] == "BLOCKED"
    assert native.call_count == scorer.call_count == 0


@pytest.mark.parametrize("change", ["missing", "extra", "duplicate", "calibration_person"])
def test_fixed_ten_slots_no_filter_or_reselection(case, monkeypatch, change):
    native, scorer = spies(monkeypatch)
    manifest = json.loads(case.args["manifest_path"].read_text())
    if change == "missing":
        manifest["runs"].pop()
    elif change == "extra":
        manifest["runs"].append(copy.deepcopy(manifest["runs"][0]))
    elif change == "duplicate":
        manifest["runs"][1]["run_id"] = manifest["runs"][0]["run_id"]
    else:
        manifest["runs"][0]["participant"] = "P01"
    case.args["manifest_sha256"] = put(case.args["manifest_path"], manifest)["sha256"]
    case.protocol["test_manifest_sha256"] = case.args["manifest_sha256"]
    case.seal()
    assert wrapper.execute(case.output, mode="score", **case.args)["status"] == "BLOCKED"
    assert native.call_count == scorer.call_count == 0


@pytest.mark.parametrize(
    "change",
    [
        "input",
        "source",
        "model",
        "wrapper",
        "consent",
        "mapping",
        "admissibility",
        "conditions",
        "pending_approval",
        "bad_evidence",
    ],
)
def test_integrity_and_review_guards(case, monkeypatch, change):
    native, scorer = spies(monkeypatch)
    if change == "input":
        p = Path(case.rows[0]["files"][case.rows[0]["run_id"] + ".csv"]["path"])
        p.write_bytes(p.read_bytes() + b"\n")
    elif change == "model":
        case.model.write_bytes(b"CHANGED_SYNTHETIC_BINARY")
    elif change in ["source", "wrapper"]:
        case.protocol["code_fingerprint" if change == "source" else "wrapper_sha256"] = "0" * 64
        case.seal()
    elif change in wrapper.REVIEW_KINDS:
        case.protocol["reviews"].pop(change)
        case.seal()
    else:
        path = Path(case.approvals_spec["path"])
        text = path.read_text()
        text = text.replace("APPROVED", "PENDING") if change == "pending_approval" else text
        if change == "bad_evidence":
            lines = list(csv.DictReader(io.StringIO(text)))
            lines[0]["evidence_sha256"] = "0" * 64
            write_csv(path, lines)
        else:
            path.write_text(text)
        case.approvals_spec["sha256"] = wrapper.digest(path.read_bytes())
        case.seal()
    result = wrapper.execute(case.output, mode="score", **case.args)
    assert result["status"] in {"BLOCKED", "FAILED"}
    assert scorer.call_count == 0
    if change != "bad_evidence":
        assert native.call_count == 0


@pytest.mark.parametrize("fails,expected", [(9, True), (8, False)])
def test_nine_of_ten_and_eight_of_ten(case, monkeypatch, fails, expected):
    scorer = Mock(
        side_effect=[outcome("fail", "no_liveness_signal")] * fails
        + [outcome("pass", "none")] * (10 - fails)
    )
    monkeypatch.setattr(wrapper, "evaluate_ear_series", scorer)
    assert wrapper.execute(case.output, mode="score", **case.args)["status"] == "SUCCESS"
    m = read_result(case)["overall"]
    assert m["KPI_met"] is expected and m["spoof_block_rate_all_frozen_trials"] == fails / 10
    assert scorer.call_count == 10


def test_insufficient_is_not_blocked(case, monkeypatch):
    monkeypatch.setattr(
        wrapper,
        "evaluate_ear_series",
        Mock(
            side_effect=[outcome("fail", "no_liveness_signal")] * 8
            + [outcome("insufficient_data", "no_face")] * 2
        ),
    )
    assert wrapper.execute(case.output, mode="score", **case.args)["status"] == "SUCCESS"
    m = read_result(case)["overall"]
    assert (m["blocked"], m["insufficient"], m["coverage"], m["KPI_met"]) == (8, 2, 0.8, False)


@pytest.mark.parametrize("failure", ["exception", "model_error", "wrong_fail_code"])
def test_system_error_stops_without_retry(case, monkeypatch, failure):
    bad = (
        RuntimeError("SYNTHETIC_FAILURE")
        if failure == "exception"
        else outcome("fail", "model_error" if failure == "model_error" else "no_face")
    )
    scorer = Mock(side_effect=[outcome("fail", "no_liveness_signal"), bad])
    monkeypatch.setattr(wrapper, "evaluate_ear_series", scorer)
    receipt = wrapper.execute(case.output, mode="score", **case.args)
    assert receipt["status"] == "FAILED" and scorer.call_count == 2
    m = read_result(case)["overall"]
    assert (m["attempted"], m["blocked"], m["error"], m["not_executed"]) == (2, 1, 1, 8)
    assert m["KPI_met"] is None and m["spoof_block_rate_all_frozen_trials"] == 0.1


def test_drift_after_audit_blocks_checker(case, monkeypatch):
    native, scorer = spies(monkeypatch)
    original = native._mock_wraps

    def drift(*args, **kwargs):
        result = original(*args, **kwargs)
        case.model.write_bytes(b"CHANGED_AFTER_NATIVE_AUDIT")
        return result

    native.side_effect = drift
    assert wrapper.execute(case.output, mode="audit", **case.args)["status"] == "FAILED"
    assert native.call_count == 1 and scorer.call_count == 0


def test_no_overwrite_or_symlink(case):
    case.output.mkdir()
    (case.output / "marker").write_text("KEEP")
    with pytest.raises(wrapper.Blocked):
        wrapper.execute(case.output, mode="score", **case.args)
    assert (case.output / "marker").read_text() == "KEEP"
    alias = case.output.parent / "alias"
    alias.symlink_to(case.output, target_is_directory=True)
    with pytest.raises(ValueError):
        wrapper.execute(alias, mode="score", **case.args)


def test_candidate_override_rejected(case, monkeypatch):
    native, scorer = spies(monkeypatch)
    lock = json.loads(case.args["lock_path"].read_text())
    lock["parameters"]["ear_threshold"] = 0.20
    case.args["lock_sha256"] = put(case.args["lock_path"], lock)["sha256"]
    case.protocol["candidate_lock_sha256"] = case.args["lock_sha256"]
    case.seal()
    assert wrapper.execute(case.output, mode="score", **case.args)["status"] == "BLOCKED"
    assert native.call_count == scorer.call_count == 0


def test_H_final_mismatch(case, monkeypatch):
    native, scorer = spies(monkeypatch)
    case.protocol["calibration_protocol"]["sha256"] = "0" * 64
    case.seal()
    assert wrapper.execute(case.output, mode="score", **case.args)["status"] == "BLOCKED"
    assert native.call_count == scorer.call_count == 0


def test_symlink_input_blocked(case, monkeypatch):
    native, scorer = spies(monkeypatch)
    p = Path(case.rows[0]["files"][case.rows[0]["run_id"] + ".csv"]["path"])
    target = p.with_suffix(".synthetic-backup")
    p.rename(target)
    p.symlink_to(target)
    assert wrapper.execute(case.output, mode="score", **case.args)["status"] == "BLOCKED"
    assert native.call_count == scorer.call_count == 0


def test_git_output_refused(case):
    (case.output.parent / ".git").mkdir()
    with pytest.raises(wrapper.Blocked):
        wrapper.execute(case.output, mode="score", **case.args)
    assert not case.output.exists()


def test_input_drift_between_runs_stops(case, monkeypatch):
    calls = []

    def change(*args):
        calls.append(args)
        p = Path(case.rows[0]["files"]["runs.csv"]["path"])
        p.write_bytes(p.read_bytes() + b"\n")
        return outcome("fail", "no_liveness_signal")

    monkeypatch.setattr(wrapper, "evaluate_ear_series", change)
    assert wrapper.execute(case.output, mode="score", **case.args)["status"] == "FAILED"
    assert len(calls) == 1
    m = read_result(case)["overall"]
    assert m["attempted"] == 1 and m["not_executed"] == 9 and m["KPI_met"] is None


def test_no_raw_reads_without_scoring_permission(case, monkeypatch):
    native, scorer = spies(monkeypatch)
    case.args["authorization"].pop("SCORING_ONLY")
    original = wrapper.read

    def forbidden_raw(path):
        assert Path(path).suffix != ".csv", "Raw input read before scoring authorization"
        return original(path)

    monkeypatch.setattr(wrapper, "read", forbidden_raw)
    assert wrapper.execute(case.output, mode="score", **case.args)["status"] == "BLOCKED"
    assert native.call_count == scorer.call_count == 0


def test_metrics_zero_and_error_are_not_KPI_success():
    assert wrapper.metrics([], True)["KPI_met"] is None
    rows = [{"status": "FAIL"}] * 9 + [{"status": "ERROR"}]
    m = wrapper.metrics(rows, True)
    assert m["blocked"] == 9 and m["error"] == 1 and m["KPI_met"] is None


def test_cli_missing_grants_is_blocked(case):
    args = ["--mode", "score", "--output", str(case.output)]
    for key in ["protocol", "lock", "manifest"]:
        args += [
            "--" + key,
            str(case.args[key + "_path"]),
            "--" + key + "-sha256",
            case.args[key + "_sha256"],
        ]
    assert wrapper.main(args) == 2
    receipt = json.loads((case.output / "execution-receipt.json").read_text())
    assert receipt["native_audit_calls"] == receipt["scorer_calls"] == 0


@pytest.mark.parametrize("kind", wrapper.REVIEW_KINDS)
def test_approval_wrong_scope_blocks_before_native_audit(case, monkeypatch, kind):
    native, scorer = spies(monkeypatch)
    spec = case.protocol["reviews"][kind]
    data = json.loads(Path(spec["path"]).read_text())
    data["scope"] = "EXPLORATORY_ONLY"
    case.protocol["reviews"][kind] = put(Path(spec["path"]), data)
    case.seal()
    assert wrapper.execute(case.output, mode="score", **case.args)["status"] == "BLOCKED"
    assert native.call_count == scorer.call_count == 0


def test_checksum_write_failure_does_not_publish_success_receipt(case, monkeypatch):
    original = wrapper.write

    def fail_checksum(path, data):
        if Path(path).name == "SHA256SUMS":
            raise OSError("SYNTHETIC_DISK_FAILURE")
        return original(path, data)

    monkeypatch.setattr(wrapper, "write", fail_checksum)
    with pytest.raises(OSError):
        wrapper.execute(case.output, mode="score", **case.args)
    assert not (case.output / "execution-receipt.json").exists()


def test_missing_manifest_cli_blocks_all_processing(case, monkeypatch):
    native, scorer = spies(monkeypatch)
    args = ["--mode", "score", "--output", str(case.output)]
    for key in ["protocol", "lock", "manifest"]:
        path = case.args[key + "_path"] if key != "manifest" else case.root / "missing.json"
        args += ["--" + key, str(path), "--" + key + "-sha256", case.args[key + "_sha256"]]
    assert wrapper.main(args) == 2
    assert native.call_count == scorer.call_count == 0
    assert not case.output.exists()


@pytest.mark.parametrize("problem", ["missing", "wrong_hash", "unapproved", "wrong_review_hash"])
def test_prior_receipt_gate_before_any_raw_input(case, monkeypatch, problem):
    if problem == "unapproved":
        case.bind_receipt(approved=False)
    spec = case.args["authorization"]["SCORING_ONLY"]
    grant = json.loads(Path(spec["path"]).read_text())
    if problem == "missing":
        grant.pop("audit_receipt")
    elif problem == "wrong_hash":
        grant["audit_receipt"]["sha256"] = "0" * 64
    elif problem == "wrong_review_hash":
        review_spec = grant["audit_receipt_review"]
        review = json.loads(Path(review_spec["path"]).read_text())
        review["audit_receipt_sha256"] = "0" * 64
        grant["audit_receipt_review"] = put(Path(review_spec["path"]), review)
    case.args["authorization"]["SCORING_ONLY"] = put(Path(spec["path"]), grant)
    native, scorer = spies(monkeypatch)
    original = wrapper.read
    raw_paths = {v["path"] for row in case.rows for v in row["files"].values()}

    def no_raw(path):
        assert str(path) not in raw_paths, "Read holdout before prior-receipt authorization gate"
        return original(path)

    monkeypatch.setattr(wrapper, "read", no_raw)
    receipt = wrapper.execute(case.output, mode="score", **case.args)
    assert receipt["status"] == "BLOCKED"
    assert native.call_count == scorer.call_count == 0


@pytest.mark.parametrize(
    "field,value",
    [
        ("mode", "score"),
        ("status", "SUCCESS"),
        ("scorer_calls", 1),
        ("schema_version", 1),
        ("native_audit_calls", 0),
        ("native_audit_pass", False),
        ("exit_code", 2),
        ("binding.calibration_H_final", "0" * 64),
        ("binding.protocol_sha256", "0" * 64),
        ("binding.candidate_lock_sha256", "0" * 64),
        ("binding.test_manifest_sha256", "0" * 64),
        ("binding.wrapper_sha256", "0" * 64),
        ("binding.wrapper_schema_version", 1),
        ("binding.code_fingerprint", "0" * 64),
        ("binding.model_binary_sha256", "0" * 64),
        ("binding.candidate_id", 24),
        ("native_lineage.approved_runs_sha256", "0" * 64),
        ("native_lineage.native_evidence_sha256", "0" * 64),
        ("native_lineage.native_evidence_review_sha256", "0" * 64),
        ("native_lineage.audit_authorization_sha256", "0" * 64),
    ],
)
def test_even_reviewed_receipt_cannot_mismatch_execution(case, monkeypatch, field, value):
    record = copy.deepcopy(case.audit_receipt)
    if "." in field:
        parent, key = field.split(".")
        record[parent][key] = value
    else:
        record[field] = value
    # Re-pin the altered synthetic receipt and create an explicit synthetic review.
    # The execution binding must still reject it, independently of checksum validity.
    case.bind_receipt(record)
    native, scorer = spies(monkeypatch)
    original = wrapper.read
    raw_paths = {v["path"] for row in case.rows for v in row["files"].values()}

    def no_raw(path):
        assert str(path) not in raw_paths
        return original(path)

    monkeypatch.setattr(wrapper, "read", no_raw)
    assert wrapper.execute(case.output, mode="score", **case.args)["status"] == "BLOCKED"
    assert native.call_count == scorer.call_count == 0


def test_valid_prior_receipt_uses_audited_snapshot_without_reaudit(case, monkeypatch):
    native, scorer = spies(monkeypatch)
    native.side_effect = AssertionError("A new audit cannot replace approved prior evidence")
    receipt = wrapper.execute(case.output, mode="score", **case.args)
    assert receipt["status"] == "SUCCESS"
    assert native.call_count == 0 and scorer.call_count == 10
    grant = json.loads(Path(case.args["authorization"]["SCORING_ONLY"]["path"]).read_text())
    assert receipt["approved_audit_receipt_sha256"] == grant["audit_receipt"]["sha256"]


def test_preparation_never_audits_scores_or_approves(case, monkeypatch):
    native, scorer = spies(monkeypatch)
    native.side_effect = AssertionError("No native audit during evidence preparation")
    scorer.side_effect = AssertionError("No scoring during evidence preparation")
    before = {s: Path(v["path"]).read_bytes() for s, v in case.args["authorization"].items()}
    original = wrapper.read

    def no_approvals_or_ear(path):
        assert str(path) != case.approvals_spec["path"], "Preparation cannot require approved_runs"
        return original(path)

    monkeypatch.setattr(wrapper, "read", no_approvals_or_ear)
    receipt = wrapper.execute(case.output, mode="prepare", **case.args)
    assert receipt["status"] == "EVIDENCE_PREPARED_NOT_APPROVED"
    assert native.call_count == scorer.call_count == 0
    assert not list(case.output.rglob("approved_runs.csv"))
    assert not list(case.output.glob("*authorization*"))
    assert all(
        Path(case.args["authorization"][s]["path"]).read_bytes() == b for s, b in before.items()
    )
    prepared = json.loads((case.output / "native-evidence.json").read_text())
    assert len(prepared["records"]) == 10
    assert prepared["scorer_calls"] == prepared["native_audit_calls"] == 0
    assert not any("samples" in r or "outcome" in r for r in prepared["records"])


@pytest.mark.parametrize("scope", ["NATIVE_AUDIT_ONLY", "SCORING_ONLY"])
def test_other_scope_cannot_authorize_preparation(case, monkeypatch, scope):
    case.args["authorization"]["EVIDENCE_PREPARATION_ONLY"] = case.args["authorization"][scope]
    native, scorer = spies(monkeypatch)
    assert wrapper.execute(case.output, mode="prepare", **case.args)["status"] == "BLOCKED"
    assert native.call_count == scorer.call_count == 0


@pytest.mark.parametrize("key", ["native_evidence_review", "native_evidence", "approvals"])
def test_audit_only_requires_native_evidence_approval(case, monkeypatch, key):
    spec = case.args["authorization"]["NATIVE_AUDIT_ONLY"]
    grant = json.loads(Path(spec["path"]).read_text())
    grant.pop(key)
    case.args["authorization"]["NATIVE_AUDIT_ONLY"] = put(Path(spec["path"]), grant)
    native, scorer = spies(monkeypatch)
    assert wrapper.execute(case.output, mode="audit", **case.args)["status"] == "BLOCKED"
    assert native.call_count == scorer.call_count == 0


def test_native_evidence_hash_alone_is_not_reviewer_approval(case, monkeypatch):
    spec = case.args["authorization"]["NATIVE_AUDIT_ONLY"]
    grant = json.loads(Path(spec["path"]).read_text())
    review_spec = grant["native_evidence_review"]
    review = json.loads(Path(review_spec["path"]).read_text())
    review["decision"] = "PENDING"
    grant["native_evidence_review"] = put(Path(review_spec["path"]), review)
    case.args["authorization"]["NATIVE_AUDIT_ONLY"] = put(Path(spec["path"]), grant)
    native, scorer = spies(monkeypatch)
    assert wrapper.execute(case.output, mode="audit", **case.args)["status"] == "BLOCKED"
    assert native.call_count == scorer.call_count == 0


@pytest.mark.parametrize("artifact", ["authorization", "receipt", "manifest"])
def test_tampering_after_review_blocks(case, monkeypatch, artifact):
    if artifact == "authorization":
        path = Path(case.args["authorization"]["SCORING_ONLY"]["path"])
    elif artifact == "receipt":
        grant = json.loads(Path(case.args["authorization"]["SCORING_ONLY"]["path"]).read_text())
        path = Path(grant["audit_receipt"]["path"])
    else:
        path = case.args["manifest_path"]
    path.write_bytes(path.read_bytes() + b" ")
    native, scorer = spies(monkeypatch)
    assert wrapper.execute(case.output, mode="score", **case.args)["status"] == "BLOCKED"
    assert native.call_count == scorer.call_count == 0


def test_complete_synthetic_lifecycle_separate_authorities(case):
    prep = json.loads((case.preparation_output / "execution-receipt.json").read_text())
    audit = case.audit_receipt
    assert prep["mode"] == "prepare" and prep["scorer_calls"] == prep["native_audit_calls"] == 0
    assert audit["mode"] == "audit" and audit["status"] == "NATIVE_AUDIT_PASS_NOT_SCORED"
    assert audit["native_audit_calls"] == 1 and audit["scorer_calls"] == 0
    result = wrapper.execute(case.output, mode="score", **case.args)
    assert result["status"] == "SUCCESS" and result["scorer_calls"] == 10
    assert result["native_audit_calls"] == 0
    assert prep["binding"] == audit["binding"] == result["binding"]
    assert not list(case.preparation_output.rglob("approved_runs.csv"))


def test_receipt_wrong_native_snapshot_is_blocked_before_raw(case, monkeypatch):
    record = copy.deepcopy(case.audit_receipt)
    record["native_view_files_sha256"]["approved_runs.csv"] = "0" * 64
    case.bind_receipt(record)
    native, scorer = spies(monkeypatch)
    original = wrapper.read
    raw_paths = {v["path"] for row in case.rows for v in row["files"].values()}

    def no_raw(path):
        assert str(path) not in raw_paths
        return original(path)

    monkeypatch.setattr(wrapper, "read", no_raw)
    assert wrapper.execute(case.output, mode="score", **case.args)["status"] == "BLOCKED"
    assert native.call_count == scorer.call_count == 0


def test_preparation_requires_own_permission_before_raw(case, monkeypatch):
    case.args["authorization"].pop("EVIDENCE_PREPARATION_ONLY")
    native, scorer = spies(monkeypatch)
    original = wrapper.read
    raw_paths = {v["path"] for row in case.rows for v in row["files"].values()}

    def no_raw(path):
        assert str(path) not in raw_paths
        return original(path)

    monkeypatch.setattr(wrapper, "read", no_raw)
    assert wrapper.execute(case.output, mode="prepare", **case.args)["status"] == "BLOCKED"
    assert native.call_count == scorer.call_count == 0


def test_native_audit_permission_gate_before_raw(case, monkeypatch):
    case.args["authorization"].pop("NATIVE_AUDIT_ONLY")
    native, scorer = spies(monkeypatch)
    original = wrapper.read
    raw_paths = {v["path"] for row in case.rows for v in row["files"].values()}

    def no_raw(path):
        assert str(path) not in raw_paths
        return original(path)

    monkeypatch.setattr(wrapper, "read", no_raw)
    assert wrapper.execute(case.output, mode="audit", **case.args)["status"] == "BLOCKED"
    assert native.call_count == scorer.call_count == 0


def test_preparation_never_parses_frame_csv(case, monkeypatch):
    native, scorer = spies(monkeypatch)
    original = wrapper.csv_rows

    def metadata_only(raw):
        assert not raw.startswith(b"t_ms,"), "Preparation must not parse frame/EAR columns"
        return original(raw)

    monkeypatch.setattr(wrapper, "csv_rows", metadata_only)
    assert (
        wrapper.execute(case.output, mode="prepare", **case.args)["status"]
        == "EVIDENCE_PREPARED_NOT_APPROVED"
    )
    assert native.call_count == scorer.call_count == 0


@pytest.mark.parametrize("change", ["wrapper", "pins", "missing_samples"])
def test_receipt_schema_duplicate_fields_consistent_before_raw(case, monkeypatch, change):
    record = copy.deepcopy(case.audit_receipt)
    if change == "wrapper":
        record["wrapper_sha256"] = "0" * 64
    elif change == "pins":
        record["requested_pins"]["lock_sha256"] = "0" * 64
    else:
        record.pop("audited_samples")
    case.bind_receipt(record)
    native, scorer = spies(monkeypatch)
    original = wrapper.read
    raw_paths = {v["path"] for row in case.rows for v in row["files"].values()}

    def no_raw(path):
        assert str(path) not in raw_paths
        return original(path)

    monkeypatch.setattr(wrapper, "read", no_raw)
    assert wrapper.execute(case.output, mode="score", **case.args)["status"] == "BLOCKED"
    assert native.call_count == scorer.call_count == 0
