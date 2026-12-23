"""Independent synthetic dataset/pairs only. No real photos, rights or weights."""

import copy
import csv
import hashlib
import json
import math
import zipfile
from itertools import combinations
from pathlib import Path

import pytest
from experiments import face_dataset_v1 as tool
from kiosk_ai.face.evaluation import digest


def csv_write(path, rows):
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


@pytest.fixture
def dataset(tmp_path, monkeypatch):
    original = tool.git_directory
    monkeypatch.setattr(tool, "git_directory", lambda p: p != Path("/tmp") and original(p))
    root = tmp_path / "synthetic-data"
    root.mkdir()
    images = []
    for split, people in tool.SPLITS.items():
        for person in sorted(people):
            for i in range(3):
                role = "reference" if i == 0 else "probe"
                path = f"images/{role}/{person}_{i}.jpg"
                file = root / path
                file.parent.mkdir(parents=True, exist_ok=True)
                b = b"\xff\xd8SYNTHETIC_NOT_A_REAL_FACE:" + f"{person}_{i}".encode() + b"\xff\xd9"
                file.write_bytes(b)
                images.append(
                    {
                        "image_id": f"{person}_{i}",
                        "person_id": person,
                        "role": role,
                        "split": split,
                        "relative_path": path,
                        "sha256": hashlib.sha256(b).hexdigest(),
                        "capture_condition": "SYNTHETIC_ONLY",
                    }
                )
    csv_write(root / "manifest_images.csv", images)
    for split in tool.SPLITS:
        selected = [r for r in images if r["split"] == split]
        pairs = []

        def pair(a, b, protocol, pairs=pairs):
            same = a["person_id"] == b["person_id"]
            return {
                "pair_id": f"PAIR_{len(pairs):03}",
                "protocol": protocol,
                "label": "1" if same else "0",
                "pair_type": "genuine" if same else "impostor",
                "person_a": a["person_id"],
                "person_b": b["person_id"],
                "image_a": a["relative_path"],
                "image_b": b["relative_path"],
            }

        for a in selected:
            for b in selected:
                if a["role"] == "reference" and b["role"] == "probe":
                    pairs.append(pair(a, b, "ref_vs_probe"))
        seen = {tuple(sorted((r["image_a"], r["image_b"]))) for r in pairs}
        for a, b in combinations(selected, 2):
            if tuple(sorted((a["relative_path"], b["relative_path"]))) not in seen:
                pairs.append(pair(a, b, "all_pairs_extra"))
        csv_write(root / (split + "_pairs.csv"), pairs)
    (root / "CONSENT.md").write_text("SYNTHETIC GROUP CLAIM, NOT A REAL SIGNATURE")
    return root, tool.audit(root, "a" * 64)


def scores(plan, split="calibration"):
    seen = []

    def embed(row):
        seen.append(row["image_id"])
        return row["person_id"]

    result = tool.score_pairs(
        plan, split, embed, lambda a, b: {"status": "ok", "similarity": 0.9 if a == b else 0.2}
    )
    result["runtime_sha256"] = "b" * 64
    for key in (
        "authorization_sha256",
        "runtime_receipt_sha256",
        "runtime_identity_sha256",
        "evaluator_sha256",
    ):
        result[key] = "c" * 64
    return result, seen


def execution(run):
    return {
        "schema_version": tool.EXECUTION_SCHEMA,
        "status": tool.SUCCESS,
        "mode": "score",
        "split": run["kind"],
        "scores_file_sha256": digest(run),
        "scores_content_sha256": digest(run),
        **{
            key: run[key]
            for key in (
                "plan_sha256",
                "runtime_sha256",
                "authorization_sha256",
                "runtime_receipt_sha256",
                "runtime_identity_sha256",
                "evaluator_sha256",
            )
        },
        "threshold_binding": run.get("threshold_binding"),
    }


def calibrate(plan, run):
    return tool.calibrate_pairs(plan, run, receipt=execution(run), scores_file_sha256=digest(run))


def runtime_fixture(tmp_path, monkeypatch):
    from kiosk_ai.face import runtime_identity

    identity = {
        "python": {"version": "synthetic", "implementation": "CPython", "abi": "synthetic"},
        "platform": {"os": "TEST", "release": "synthetic", "architecture": "synthetic"},
        "distributions": {
            name: {
                "version": "0.0.104+egate.cv2contrib.2" if name == "deepface" else "synthetic",
                "metadata_sha256": "a" * 64,
                "record_sha256": "b" * 64,
                "wheel_metadata_sha256": "c" * 64,
            }
            for name in runtime_identity.DISTRIBUTIONS
        },
        "cv2": {
            "active_version": "TEST",
            "native_sha256": "d" * 64,
            "build_information_sha256": "e" * 64,
            "record_owner": "opencv-contrib-python",
        },
    }
    receipt = {
        "schema_version": 2,
        "runtime_identity": identity,
        "source_receipts": {"TEST": "f" * 64},
        "approval": {
            "status": "APPROVED",
            "scope": "runtime",
            "reviewer": "SYNTHETIC",
            "decision_ref": "TEST_ONLY",
            "approved_at": "TEST_ONLY",
        },
    }
    path = tmp_path / "runtime.TEST.json"
    path.write_text(json.dumps(receipt))
    pin = tool.file_sha(path)
    monkeypatch.setenv("EGATE_RUNTIME_RECEIPT", str(path))
    monkeypatch.setenv("EGATE_RUNTIME_RECEIPT_SHA256", pin)
    contract = {
        "supply_chain_receipt_sha256": pin,
        "execution_contract": {
            "runtime_identity": copy.deepcopy(identity),
            "versions": {n: r["version"] for n, r in identity["distributions"].items()},
            "weights": {"arcface_weights.h5": tool.ARCFACE_SHA},
        },
    }
    auth = {
        "runtime_sha256": digest(contract),
        "runtime_identity_sha256": digest(identity),
        "approved_runtime_receipt": {"path": str(path), "sha256": pin},
    }
    return contract, auth


def lock_for(plan, proposal):
    return {
        "status": "APPROVED_EVALUATION_ONLY",
        "plan_sha256": digest(plan),
        "proposal_sha256": digest(proposal),
        "runtime_sha256": "b" * 64,
        "threshold": proposal["threshold"],
        "owner": "SYNTHETIC_OWNER",
        "reviewer": "SYNTHETIC_REVIEWER",
        "evidence_ref": "SYNTHETIC_ONLY",
        "locked_at": "2026-01-01T00:00:00+00:00",
    }


def test_exact_fixed_counts_excludes_extra(dataset):
    _, plan = dataset
    assert len(plan["images"]) == 15
    assert len(plan["pairs"]) == 26 and all(r["protocol"] == "ref_vs_probe" for r in plan["pairs"])
    assert plan["excluded_all_pairs_extra"] == {"calibration": 7, "test": 18}
    assert plan["identity_namespace"] == "FACE_DATASET_V1"


def test_calibration_never_embeds_test(dataset):
    _, plan = dataset
    result, seen = scores(plan)
    assert len(result["pairs"]) == 8 and len(seen) == 6
    assert all(x.startswith(("P01_", "P02_")) for x in seen)


def test_reference_cached_once_per_image(dataset):
    _, plan = dataset
    result, seen = scores(plan, "test")
    assert len(result["pairs"]) == 18 and len(seen) == len(set(seen)) == 9


def test_raw_cosine_threshold_boundary_and_ranking(dataset):
    _, plan = dataset
    run, _ = scores(plan)
    value = 0.12345678912345678
    for r in run["pairs"]:
        if r["label"] == "diff":
            r["score"] = value
    proposal = calibrate(plan, run)
    assert proposal["threshold"] == 0.9 and proposal["grid_index"] == 180
    assert all(r["score"] == value for r in run["pairs"] if r["label"] == "diff")
    assert proposal["metrics"]["far"]["count"] == 0 and proposal["metrics"]["frr"]["count"] == 0
    assert proposal["ranking"][0]["far"]["count"] == 0 and proposal["production_approved"] is False
    assert json.loads(json.dumps(proposal))["threshold"] == proposal["threshold"]


def test_test_scores_cannot_calibrate(dataset):
    _, plan = dataset
    run, _ = scores(plan, "test")
    with pytest.raises(ValueError):
        calibrate(plan, run)


def test_errors_preserved_not_successfully_blocked(dataset):
    _, plan = dataset

    def embed(row):
        if row["image_id"] == "P01_0":
            raise LookupError("FACE_NOT_DETECTED")
        return row["person_id"]

    run = tool.score_pairs(
        plan, "calibration", embed, lambda *_: {"status": "ok", "similarity": 0.9}
    )
    run["runtime_sha256"] = "b" * 64
    for key in (
        "authorization_sha256",
        "runtime_receipt_sha256",
        "runtime_identity_sha256",
        "evaluator_sha256",
    ):
        run[key] = "c" * 64
    assert len(run["pairs"]) == 8 and any(r["status"] == "ERROR" for r in run["pairs"])
    with pytest.raises(ValueError, match="incomplete"):
        calibrate(plan, run)


@pytest.mark.parametrize("code", ["MULTIPLE_FACES", "FACE_NOT_DETECTED"])
def test_detector_errors_recorded(dataset, code):
    _, plan = dataset

    def fail(_):
        raise LookupError(code)

    run = tool.score_pairs(plan, "calibration", fail, lambda *_: pytest.fail("match called"))
    assert len(run["pairs"]) == 8 and all(
        r["status"] == "ERROR" and code in r["errors"] for r in run["pairs"]
    )


def test_runtime_error_stops_not_pair_rejection(dataset):
    _, plan = dataset

    def fail(_):
        raise RuntimeError("MODEL_ERROR drift")

    with pytest.raises(RuntimeError):
        tool.score_pairs(plan, "calibration", fail, None)


def test_nan_score_kept_as_error(dataset):
    _, plan = dataset
    run = tool.score_pairs(
        plan, "calibration", lambda _: 0, lambda *_: {"status": "ok", "similarity": float("nan")}
    )
    assert len(run["pairs"]) == 8 and all(
        r["status"] == "ERROR" and r["score"] is None for r in run["pairs"]
    )


def test_locked_test_full_denominators(dataset):
    _, plan = dataset
    cal, _ = scores(plan)
    proposal = calibrate(plan, cal)
    lock = lock_for(plan, proposal)
    test, _ = scores(plan, "test")
    test["threshold_lock_sha256"] = digest(lock)
    test["threshold_binding"] = {"synthetic": "bound"}
    result = tool.evaluate_test(
        plan,
        test,
        lock,
        proposal,
        receipt=execution(test),
        scores_file_sha256=digest(test),
        binding=test["threshold_binding"],
    )
    m = result["metrics"]
    assert m["far"]["denominator"] == 12 and m["frr"]["denominator"] == 6
    assert m["confusion"] == {"tp": 6, "tn": 12, "fp": 0, "fn": 0}
    assert result["coverage_complete"] and result["production_approved"] is False
    assert m["far"]["wilson95"][1] > 0  # Observed FAR=0 does not prove population FAR=0.


@pytest.mark.parametrize("change", ["threshold", "runtime", "owner", "plan"])
def test_bad_lock_rejected(dataset, change):
    _, plan = dataset
    cal, _ = scores(plan)
    proposal = calibrate(plan, cal)
    lock = lock_for(plan, proposal)
    if change == "threshold":
        lock["threshold"] = 0.5
    elif change == "runtime":
        lock["runtime_sha256"] = "c" * 64
    elif change == "owner":
        lock["reviewer"] = lock["owner"]
    else:
        lock["plan_sha256"] = "0" * 64
    with pytest.raises(ValueError):
        tool.check_lock(plan, lock, proposal, "b" * 64)


@pytest.mark.parametrize(
    "change", ["cross_split", "duplicate", "extra_protocol", "reference_role", "image_path"]
)
def test_invalid_plan(dataset, change):
    _, plan = dataset
    plan = copy.deepcopy(plan)
    if change == "cross_split":
        plan["images"][0]["split"] = "test"
    elif change == "duplicate":
        plan["pairs"][1] = copy.deepcopy(plan["pairs"][0])
    elif change == "extra_protocol":
        plan["pairs"][0]["protocol"] = "all_pairs_extra"
    elif change == "reference_role":
        plan["images"][0]["role"] = "probe"
    else:
        plan["images"][0]["relative_path"] = "../escape.jpg"
    with pytest.raises((ValueError, KeyError)):
        tool.validate_plan(plan)


@pytest.mark.parametrize("change", ["checksum", "duplicate_bytes", "bad_label", "bad_split"])
def test_audit_failures(dataset, change):
    root, _ = dataset
    if change in ["checksum", "duplicate_bytes", "bad_split"]:
        p = root / "manifest_images.csv"
        rows = list(csv.DictReader(p.open()))
        if change == "checksum":
            rows[0]["sha256"] = "0" * 64
        elif change == "duplicate_bytes":
            (root / rows[1]["relative_path"]).write_bytes(
                (root / rows[0]["relative_path"]).read_bytes()
            )
            rows[1]["sha256"] = rows[0]["sha256"]
        else:
            rows[0]["split"] = "test"
    else:
        p = root / "calibration_pairs.csv"
        rows = list(csv.DictReader(p.open()))
        rows[0]["label"] = "0" if rows[0]["label"] == "1" else "1"
    csv_write(p, rows)
    with pytest.raises(ValueError):
        tool.audit(root, "a" * 64)


def test_missing_rights_blocks_before_import_or_image_access(dataset, tmp_path):
    root, plan = dataset
    with pytest.raises(FileNotFoundError):
        tool.real_score(
            plan,
            root,
            tmp_path / "models",
            "calibration",
            tmp_path / "no-authorization.json",
            "0" * 64,
            tmp_path / "out",
        )
    assert not (tmp_path / "out").exists()


def test_group_claim_not_approved_rights(dataset, tmp_path):
    _, plan = dataset

    def put(n, d):
        p = tmp_path / n
        p.write_text(json.dumps(d))
        return {"path": str(p), "sha256": tool.file_sha(p)}

    doc = put(
        "group.json",
        {
            "approved": False,
            "artifact_sha256": "a" * 64,
            "reviewer": "",
            "evidence_ref": "CONSENT.md",
            "scope": "GROUP_CLAIM",
        },
    )
    spec = put(
        "auth.json",
        {
            "approved": True,
            "purpose": "FACE_CALIBRATION_SCORES",
            "plan_sha256": digest(plan),
            "reviewer": "TEST",
            "evidence_ref": "SYNTHETIC",
            "dataset_rights": doc,
            "weights_rights": doc,
        },
    )
    with pytest.raises(ValueError):
        tool.rights_gate(Path(spec["path"]), spec["sha256"], plan, "calibration")


def test_zip_safety_and_no_overwrite(dataset, tmp_path):
    root, plan = dataset
    archive = tmp_path / "synthetic.zip"
    with zipfile.ZipFile(archive, "w") as z:
        for p in root.rglob("*"):
            if p.is_file():
                z.write(p, str(p.relative_to(root)))
    out, data = tool.unpack(archive, tool.file_sha(archive), tmp_path / "out")
    assert tool.audit(data, "a" * 64)["pairs"] == plan["pairs"]
    with pytest.raises(ValueError):
        tool.unpack(archive, tool.file_sha(archive), out)
    evil = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil, "w") as z:
        z.writestr("../escape", "bad")
    with pytest.raises(ValueError):
        tool.unpack(evil, tool.file_sha(evil), tmp_path / "evil-out")
    assert not (tmp_path / "evil-out").exists()


def test_failed_model_run_keeps_failure_receipt_not_success(dataset, tmp_path, monkeypatch):
    root, plan = dataset
    output = tmp_path / "failed"

    def fail(*args):
        output.mkdir()
        raise RuntimeError("MODEL_ERROR: synthetic failure")

    monkeypatch.setattr(tool, "_real_score", fail)
    with pytest.raises(RuntimeError, match="MODEL_ERROR"):
        tool.real_score(plan, root, tmp_path, "calibration", tmp_path / "auth", "a" * 64, output)
    receipt = json.loads((output / "execution-receipt.json").read_text())
    assert receipt["status"] == "FAILED_NOT_A_VALID_BENCHMARK"
    assert receipt["automatic_retry"] is False
    assert not (output / "scores.json").exists()


def test_report_output_cannot_be_in_git(tmp_path):
    repo = tmp_path / "git-repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    with pytest.raises(ValueError, match="outside Git"):
        tool.report_file(repo / "report.json", {})


def test_existing_output_not_changed_by_failed_run(dataset, tmp_path):
    root, plan = dataset
    output = tmp_path / "existing"
    output.mkdir()
    marker = output / "keep"
    marker.write_text("unchanged")
    with pytest.raises(ValueError, match="already exists"):
        tool.real_score(plan, root, tmp_path, "calibration", tmp_path / "missing", "a" * 64, output)
    assert marker.read_text() == "unchanged"
    assert list(output.iterdir()) == [marker]


@pytest.mark.parametrize(
    "drift", [False, True, "missing_runtime", "wrong_version", "missing_test_lock"]
)
def test_real_route_wiring_is_shared_and_contract_drift_is_fatal(
    dataset, tmp_path, monkeypatch, drift
):
    import sys
    from types import SimpleNamespace

    # Orchestration tests must also run in stdlib-only CI. Stub import boundaries,
    # not just functions after importing optional native/model dependencies.
    embedder = SimpleNamespace(warmup_face_model=None)
    matcher = SimpleNamespace(verify_match=None)
    provenance = SimpleNamespace(runtime_contract=None, save_reference=None)
    shared = SimpleNamespace(extract_face_embedding=None)
    for name, module in {
        "embedder": embedder,
        "matcher": matcher,
        "provenance": provenance,
        "shared": shared,
    }.items():
        monkeypatch.setitem(sys.modules, "kiosk_ai.face." + name, module)

    root, plan = dataset
    contract, auth = runtime_fixture(tmp_path, monkeypatch)
    evidence = tmp_path / "synthetic-rights.json"
    evidence.write_text("SYNTHETIC_ONLY")
    for name in ("dataset_rights", "weights_rights"):
        auth[name] = {"path": str(evidence), "sha256": tool.file_sha(evidence)}
    for key in ("DEEPFACE_HOME", "DEEPFACE_BACKEND_ENGINE", "TF_USE_LEGACY_KERAS"):
        monkeypatch.setenv(key, "SYNTHETIC")
    monkeypatch.setattr(tool, "rights_gate", lambda *a: auth)
    monkeypatch.setattr(tool.socket, "if_nameindex", lambda: [(1, "lo")])
    monkeypatch.setattr(provenance, "runtime_contract", lambda **kw: contract)
    monkeypatch.setattr(embedder, "warmup_face_model", lambda: None)
    monkeypatch.setitem(
        sys.modules, "cv2", SimpleNamespace(IMREAD_COLOR=1, imread=lambda *a: object())
    )
    calls = []

    def extract(image):
        calls.append(image)
        if drift is True:
            contract["execution_contract"]["versions"]["deepface"] = "changed"
        return [1.0]  # Not a real embedding; production validation has its own tests.

    original = json.loads(json.dumps(contract))
    # Return fresh copies: mutation must not silently change the expected snapshot.
    monkeypatch.setattr(
        provenance, "runtime_contract", lambda **kw: json.loads(json.dumps(contract))
    )
    monkeypatch.setattr(shared, "extract_face_embedding", extract)
    monkeypatch.setattr(
        matcher, "verify_match", lambda a, b: {"status": "ok", "similarity": 0.123456789123}
    )
    saved = []

    def save(path, vector, record):
        assert record == original
        saved.append(path)
        path.write_bytes(b"SYNTHETIC_NOT_AN_EMBEDDING")

    monkeypatch.setattr(provenance, "save_reference", save)
    auth_file = tmp_path / "auth.json"
    auth_file.write_text(json.dumps(auth))
    output = tmp_path / "mock-run"
    if drift == "missing_runtime":
        monkeypatch.delenv("EGATE_RUNTIME_RECEIPT")
    elif drift == "wrong_version":
        contract["execution_contract"]["versions"]["deepface"] = "0.0.104"
    split = "test" if drift == "missing_test_lock" else "calibration"
    args = (plan, root, tmp_path, split, auth_file, tool.file_sha(auth_file), output)
    if isinstance(drift, str):
        with pytest.raises((ValueError, KeyError, TypeError)):
            tool.real_score(*args)
        assert calls == [] and saved == []
        assert not output.exists()
    elif drift:
        with pytest.raises(tool.RuntimeChangedError):
            tool.real_score(*args)
        assert len(calls) == 1 and saved == []
        assert not (output / "scores.json").exists()
        assert json.loads((output / "execution-receipt.json").read_text())["status"].startswith(
            "FAILED"
        )
    else:
        run = tool.real_score(*args)
        assert len(calls) == len(saved) == 6
        assert len(run["pairs"]) == 8
        assert all(r["score"] == 0.123456789123 for r in run["pairs"])
        assert json.loads((output / "execution-receipt.json").read_text())["status"].startswith(
            "SUCCESS"
        )


@pytest.mark.parametrize("problem", [None, "version", "identity", "missing", "unapproved", "pin"])
def test_exact_receipt_runtime_not_version_allowlist(tmp_path, monkeypatch, problem):
    contract, auth = runtime_fixture(tmp_path, monkeypatch)
    if problem == "version":
        contract["execution_contract"]["versions"]["deepface"] = "0.0.104"
        auth["runtime_sha256"] = digest(contract)
    elif problem == "identity":
        contract["execution_contract"]["runtime_identity"]["cv2"]["native_sha256"] = "0" * 64
        auth["runtime_sha256"] = digest(contract)
    elif problem == "missing":
        monkeypatch.delenv("EGATE_RUNTIME_RECEIPT")
    elif problem == "pin":
        auth["approved_runtime_receipt"]["sha256"] = "0" * 64
    elif problem == "unapproved":
        path = Path(auth["approved_runtime_receipt"]["path"])
        doc = json.loads(path.read_text())
        doc["approval"]["status"] = "PENDING"
        path.write_text(json.dumps(doc))
        new_pin = tool.file_sha(path)
        monkeypatch.setenv("EGATE_RUNTIME_RECEIPT_SHA256", new_pin)
        auth["approved_runtime_receipt"]["sha256"] = new_pin
    if problem:
        with pytest.raises((ValueError, KeyError, FileNotFoundError, IsADirectoryError)):
            tool.approved_runtime(contract, auth)
    else:
        pin, identity = tool.approved_runtime(contract, auth)
        assert pin == auth["approved_runtime_receipt"]["sha256"]
        assert identity == auth["runtime_identity_sha256"]
        assert (
            contract["execution_contract"]["versions"]["deepface"] == "0.0.104+egate.cv2contrib.2"
        )


@pytest.mark.parametrize(
    "problem",
    [
        None,
        "missing",
        "receipt_hash",
        "scores_hash",
        "failed",
        "partial",
        "split",
        "pair",
        "runtime",
        "authorization",
    ],
)
def test_execution_receipt_byte_bound_before_calibration(dataset, tmp_path, problem):
    _, plan = dataset
    run, _ = scores(plan)
    raw = json.dumps(run).encode()
    score_path = tmp_path / "scores.json"
    score_path.write_bytes(raw)
    receipt = execution(run)
    receipt["scores_file_sha256"] = tool.file_sha(score_path)
    if problem == "scores_hash":
        receipt["scores_file_sha256"] = "0" * 64
    elif problem in {"failed", "partial"}:
        receipt["status"] = problem.upper()
    elif problem == "split":
        receipt["split"] = "test"
    elif problem == "pair":
        run["pairs"][0] = copy.deepcopy(next(r for r in plan["pairs"] if r["split"] == "test"))
        score_path.write_text(json.dumps(run))
        receipt["scores_file_sha256"] = tool.file_sha(score_path)
    elif problem == "runtime":
        receipt["runtime_sha256"] = "0" * 64
    elif problem == "authorization":
        receipt["authorization_sha256"] = "0" * 64
    path = tmp_path / "receipt.json"
    if problem != "missing":
        path.write_text(json.dumps(receipt))
    pin = "0" * 64 if problem in {"missing", "receipt_hash"} else tool.file_sha(path)
    if problem:
        with pytest.raises((ValueError, KeyError, FileNotFoundError)):
            tool.load_execution(plan, score_path, path, pin, "calibration")
    else:
        loaded, accepted, sha = tool.load_execution(plan, score_path, path, pin, "calibration")
        proposal = tool.calibrate_pairs(plan, loaded, receipt=accepted, scores_file_sha256=sha)
        assert proposal["calibration_scores_file_sha256"] == tool.file_sha(score_path)


def threshold_files(plan, tmp_path):
    run, _ = scores(plan)
    proposal = calibrate(plan, run)
    lock = lock_for(plan, proposal)

    def save(name, doc):
        path = tmp_path / name
        path.write_text(json.dumps(doc))
        return {"path": str(path), "sha256": tool.file_sha(path)}

    auth = {
        "threshold_proposal": save("proposal.json", proposal),
        "threshold_lock": save("lock.json", lock),
    }
    approval = {
        "status": "APPROVED",
        "scope": "FACE_THRESHOLD_TEST_LOCK",
        "reviewer": lock["reviewer"],
        "decision_ref": "SYNTHETIC_ONLY",
        "approved_at": "TEST_ONLY",
        "plan_sha256": digest(plan),
        "runtime_sha256": run["runtime_sha256"],
        "lock_file_sha256": auth["threshold_lock"]["sha256"],
        "proposal_file_sha256": auth["threshold_proposal"]["sha256"],
    }
    auth["threshold_approval"] = save("approval.json", approval)
    return auth, Path(auth["threshold_lock"]["path"]), Path(auth["threshold_proposal"]["path"])


@pytest.mark.parametrize(
    "problem",
    [
        None,
        "missing_approval",
        "pending_approval",
        "wrong_reviewer",
        "lock_hash",
        "proposal_hash",
        "approval_lock",
        "wrong_lock_path",
        "runtime",
        "mutated_lock",
    ],
)
def test_test_authorization_pins_independent_approval_and_exact_lock(dataset, tmp_path, problem):
    _, plan = dataset
    auth, lock, proposal = threshold_files(plan, tmp_path)
    runtime = "b" * 64
    if problem == "missing_approval":
        del auth["threshold_approval"]
    elif problem in {"pending_approval", "wrong_reviewer", "approval_lock"}:
        path = Path(auth["threshold_approval"]["path"])
        doc = json.loads(path.read_text())
        key = {
            "pending_approval": "status",
            "wrong_reviewer": "reviewer",
            "approval_lock": "lock_file_sha256",
        }[problem]
        doc[key] = "PENDING" if problem == "pending_approval" else "WRONG"
        path.write_text(json.dumps(doc))
        auth["threshold_approval"]["sha256"] = tool.file_sha(path)
    elif problem in {"lock_hash", "proposal_hash"}:
        auth["threshold_lock" if problem == "lock_hash" else "threshold_proposal"]["sha256"] = (
            "0" * 64
        )
    elif problem == "wrong_lock_path":
        lock = tmp_path / "different.json"
    elif problem == "runtime":
        runtime = "0" * 64
    elif problem == "mutated_lock":
        lock.write_text(lock.read_text() + " ")
    if problem:
        with pytest.raises((ValueError, KeyError, FileNotFoundError)):
            tool.approved_threshold(auth, plan, lock, proposal, runtime)
    else:
        accepted, _, binding = tool.approved_threshold(auth, plan, lock, proposal, runtime)
        assert accepted["threshold"] == calibrate(plan, scores(plan)[0])["threshold"]
        assert binding["lock_file_sha256"] == tool.file_sha(lock)


@pytest.mark.parametrize("problem", ["missing_receipt", "failed_receipt", "binding", "cross_split"])
def test_test_evaluation_rejects_invalid_execution(dataset, problem):
    _, plan = dataset
    proposal = calibrate(plan, scores(plan)[0])
    lock = lock_for(plan, proposal)
    run, _ = scores(plan, "test")
    run.update(threshold_lock_sha256=digest(lock), threshold_binding={"synthetic": "approved"})
    receipt = execution(run)
    binding = run["threshold_binding"]
    if problem == "missing_receipt":
        receipt = {}
    elif problem == "failed_receipt":
        receipt["status"] = "FAILED"
    elif problem == "binding":
        binding = {"synthetic": "WRONG"}
    else:
        run["kind"] = "calibration"
    with pytest.raises((KeyError, ValueError)):
        tool.evaluate_test(
            plan,
            run,
            lock,
            proposal,
            receipt=receipt,
            scores_file_sha256=digest(run),
            binding=binding,
        )


@pytest.mark.parametrize("problem", ["hash", "purpose", "pending", "plan", "missing"])
def test_wrong_test_authorization_blocks_before_runtime_or_images(dataset, tmp_path, problem):
    root, plan = dataset
    auth = {
        "approved": True,
        "purpose": "FACE_TEST_SCORES",
        "plan_sha256": digest(plan),
        "reviewer": "SYNTHETIC",
        "evidence_ref": "SYNTHETIC_ONLY",
    }
    if problem == "purpose":
        auth["purpose"] = "FACE_CALIBRATION_SCORES"
    elif problem == "pending":
        auth["approved"] = False
    elif problem == "plan":
        auth["plan_sha256"] = "0" * 64
    path = tmp_path / "test-auth.json"
    path.write_text(json.dumps(auth))
    pin = "0" * 64 if problem == "hash" else tool.file_sha(path)
    if problem == "missing":
        path.unlink()  # synthetic fixture only
    out = tmp_path / "test-output"
    with pytest.raises((ValueError, KeyError, FileNotFoundError)):
        tool.real_score(plan, root, tmp_path, "test", path, pin, out)
    assert not out.exists()


def test_wrong_split_receipt_never_reads_test_scores_payload(dataset, tmp_path, monkeypatch):
    _, plan = dataset
    run, _ = scores(plan, "test")
    receipt = execution(run)
    path = tmp_path / "test-receipt.json"
    path.write_text(json.dumps(receipt))
    scores_path = tmp_path / "DO_NOT_OPEN_TEST_SCORES.json"
    original = tool.file_sha

    def guarded(p):
        assert p != scores_path, "Read test scores while calibrating"
        return original(p)

    monkeypatch.setattr(tool, "file_sha", guarded)
    with pytest.raises(ValueError, match="payload not read"):
        tool.load_execution(plan, scores_path, path, original(path), "calibration")


def test_in_memory_scores_tamper_cannot_reuse_success_receipt(dataset):
    _, plan = dataset
    run, _ = scores(plan)
    receipt = execution(run)
    original_sha = digest(run)
    run["pairs"][0]["score"] = 0.123456789
    with pytest.raises(ValueError, match="execution receipt"):
        tool.calibrate_pairs(plan, run, receipt=receipt, scores_file_sha256=original_sha)


def test_grid_exactly_201_points_including_endpoints():
    grid = tool.threshold_grid()
    assert grid == [k / 200 for k in range(201)]
    assert len(grid) == len(set(grid)) == 201
    assert grid[0] == 0.0 and grid[-1] == 1.0


def class_scores(run, same, diff):
    for label, values in (("same", same), ("diff", diff)):
        for row, value in zip(
            [r for r in run["pairs"] if r["label"] == label], values, strict=True
        ):
            row["score"] = value


def test_grid_far_filter_then_min_frr_then_highest_threshold(dataset):
    _, plan = dataset
    run, _ = scores(plan)
    class_scores(run, [0.7, 0.8, 0.9, 1.0], [0.2, 0.3, 0.4, 0.5])
    result = calibrate(plan, run)
    assert len(result["grid_results"]) == 201
    assert all(r["far"]["count"] == 0 for r in result["ranking"])
    assert result["threshold"] == 0.7 and result["grid_index"] == 140
    assert result["metrics"]["frr"]["count"] == 0
    tied = [r for r in result["ranking"] if r["frr"]["count"] == 0]
    assert len(tied) > 1 and result["threshold"] == max(r["threshold"] for r in tied)
    assert any(r["far"]["count"] > 0 for r in result["grid_results"])


def test_far_zero_is_required_even_when_frr_is_worse(dataset):
    _, plan = dataset
    run, _ = scores(plan)
    class_scores(run, [0.9] * 4, [0.95] * 4)
    result = calibrate(plan, run)
    assert result["threshold"] == 1.0
    assert result["metrics"]["far"]["count"] == 0
    assert result["metrics"]["frr"]["count"] == 4  # No invented FRR eligibility cutoff.


def test_no_valid_grid_candidate_returns_failure_without_threshold_or_lock(dataset):
    _, plan = dataset
    run, _ = scores(plan)
    class_scores(run, [1.0] * 4, [1.0] * 4)
    result = calibrate(plan, run)
    assert result["status"] == "CALIBRATION_FAILED"
    assert result["threshold"] is None and result["grid_index"] is None
    assert result["metrics"] is None and result["ranking"] == []
    assert len(result["grid_results"]) == 201
    assert "lock" not in result and result["production_approved"] is False
    with pytest.raises(ValueError):
        tool.check_lock(plan, lock_for(plan, result), result, run["runtime_sha256"])


def test_production_comparator_boundary_is_greater_or_equal(dataset):
    _, plan = dataset
    run, _ = scores(plan)
    class_scores(run, [0.5] * 4, [0.5] * 4)
    result = calibrate(plan, run)
    boundary = result["grid_results"][100]
    assert boundary["threshold"] == 0.5
    assert boundary["confusion"] == {"tp": 4, "fn": 0, "fp": 4, "tn": 0}
    assert result["grid_results"][101]["confusion"] == {"tp": 0, "fn": 4, "fp": 0, "tn": 4}


def test_grid_never_rounds_raw_cosine_and_never_calls_nextafter(dataset, monkeypatch):
    _, plan = dataset
    run, _ = scores(plan)
    value = 0.8999999999991
    class_scores(run, [0.9] * 4, [value] * 4)
    monkeypatch.setattr(
        math, "nextafter", lambda *a: pytest.fail("nextafter policy/fallback invoked")
    )
    result = calibrate(plan, run)
    assert result["threshold"] == 0.9  # Rounding impostor to 0.9 would instead force threshold=1.
    assert result["threshold"] == result["grid_index"] / 200
    assert all(r["score"] == value for r in run["pairs"] if r["label"] == "diff")
    class_scores(run, [1.0] * 4, [1.0] * 4)
    assert calibrate(plan, run)["status"] == "CALIBRATION_FAILED"  # No fallback on failure either.


@pytest.mark.parametrize(
    "problem", ["nan", "inf", "missing_score", "missing_pair", "invalid_label"]
)
def test_grid_invalid_calibration_inputs_fail_closed(dataset, problem):
    _, plan = dataset
    run, _ = scores(plan)
    receipt, original_sha = execution(run), digest(run)
    if problem == "missing_score":
        del run["pairs"][0]["score"]
    elif problem == "missing_pair":
        run["pairs"].pop()
    elif problem == "invalid_label":
        run["pairs"][0]["label"] = "UNKNOWN"
    else:
        run["pairs"][0]["score"] = float(problem)
    with pytest.raises((ValueError, KeyError)):
        tool.calibrate_pairs(plan, run, receipt=receipt, scores_file_sha256=original_sha)


@pytest.mark.parametrize("problem", ["old_policy", "non_grid", "wrong_index"])
def test_test_lock_rejects_proposal_from_superseded_or_non_grid_policy(dataset, problem):
    _, plan = dataset
    run, _ = scores(plan)
    proposal = calibrate(plan, run)
    if problem == "old_policy":
        proposal["selection_policy"] = "nextafter-historical"
    elif problem == "non_grid":
        proposal["threshold"] = 0.9000000000001
    else:
        proposal["grid_index"] = 179
    lock = lock_for(plan, proposal)
    with pytest.raises(ValueError):
        tool.check_lock(plan, lock, proposal, run["runtime_sha256"])


def test_cli_no_candidate_writes_failed_report_and_returns_nonzero(dataset, tmp_path):
    _, plan = dataset
    run, _ = scores(plan)
    class_scores(run, [1.0] * 4, [1.0] * 4)
    plan_path, scores_path, receipt_path = [
        tmp_path / name for name in ("plan.json", "scores.json", "receipt.json")
    ]
    plan_path.write_text(json.dumps(plan))
    scores_path.write_text(json.dumps(run))
    receipt = execution(run)
    receipt["scores_file_sha256"] = tool.file_sha(scores_path)
    receipt_path.write_text(json.dumps(receipt))
    output = tmp_path / "failed-report.json"
    assert (
        tool.main(
            [
                "calibrate",
                "--plan",
                str(plan_path),
                "--scores",
                str(scores_path),
                "--execution-receipt",
                str(receipt_path),
                "--execution-receipt-sha256",
                tool.file_sha(receipt_path),
                "--output",
                str(output),
            ]
        )
        == 1
    )
    report = json.loads(output.read_text())
    assert report["status"] == "CALIBRATION_FAILED" and report["threshold"] is None
    assert not list(tmp_path.glob("*lock*"))
