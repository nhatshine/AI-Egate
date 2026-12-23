"""Fixed ref_vs_probe adapter. No download; real inference requires reviewed rights/lock."""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import os
import re
import socket
import stat
import sys
import time
import zipfile
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from statistics import median

from kiosk_ai.face.evaluation import RuntimeChangedError, digest, file_sha, metrics

PROTOCOL = "aiegate-face-ref-vs-probe-v1"
NAMESPACE = "FACE_DATASET_V1"
SPLITS = {"calibration": {"P01", "P02"}, "test": {"P03", "P04", "P05"}}
COUNTS = {"calibration": {"same": 4, "diff": 4}, "test": {"same": 6, "diff": 12}}
ARCFACE_SHA = "6336979c0c602cae08d1122a66f4dfb862d059bbcd8ef80306aef2b2249b0c93"
EXECUTION_SCHEMA = 2
SUCCESS = "SUCCESS_SCORES_NOT_PRODUCTION_APPROVAL"
SELECTION_POLICY = "grid-005-far0-minfrr-highest-v1"


def threshold_grid():
    """Exactly 201 grid points; no repeated float addition or score rounding."""
    return [k / 200 for k in range(201)]


def require(value, message):
    if not value:
        raise ValueError(message)


def safe(path):
    path = Path(path).absolute()
    require(
        ".." not in path.parts and not any(p.is_symlink() for p in (path, *path.parents)),
        "Unsafe path/symlink",
    )
    return path


def relative(value):
    p = PurePosixPath(value)
    require(
        value and not p.is_absolute() and ".." not in p.parts and "\\" not in value,
        "Unsafe relative path",
    )
    return p


def git_directory(path):
    return (path / ".git").exists()


def fresh(path):
    path = safe(path)
    require(
        not path.exists()
        and path.parent.is_dir()
        and not any(git_directory(p) for p in (path.parent, *path.parents)),
        "Output must be new outside Git",
    )
    path.mkdir(mode=0o700)
    return path


def write(path, value):
    raw = (
        value
        if isinstance(value, bytes)
        else (json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode()
    )
    with os.fdopen(
        os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), "wb"
    ) as f:
        f.write(raw)


def report_file(path, value):
    path = safe(path)
    require(not any(git_directory(p) for p in path.parents), "Report must be outside Git")
    write(path, value)


def load(path):
    from kiosk_ai.face.attestation import strict_json

    return strict_json(safe(path).read_bytes())


def table(path):
    reader = csv.DictReader(
        io.StringIO(safe(path).read_text(encoding="utf-8-sig"), newline=""), strict=True
    )
    require(
        reader.fieldnames and len(reader.fieldnames) == len(set(reader.fieldnames)), "Bad header"
    )
    rows = list(reader)
    require(all(None not in r and all(v is not None for v in r.values()) for r in rows), "Bad CSV")
    return rows


def unpack(archive, expected, output):
    archive = safe(archive)
    require(file_sha(archive) == expected, "ZIP hash mismatch")
    with zipfile.ZipFile(archive) as z:
        infos = z.infolist()
        require(len(infos) == len({x.filename for x in infos}), "Duplicate ZIP paths")
        require(sum(x.file_size for x in infos) <= 100 * 1024 * 1024, "ZIP too large")
        for x in infos:
            relative(x.filename)
            require(
                not stat.S_ISLNK(x.external_attr >> 16) and not x.flag_bits & 1,
                "ZIP link/encryption",
            )
            require(not x.is_dir(), "Unexpected directory entry")
        require(z.testzip() is None, "ZIP CRC error")
        output = fresh(output)
        dataset = output / "dataset"
        dataset.mkdir(mode=0o700)
        for x in infos:
            path = dataset / x.filename
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            write(path, z.read(x))
    require(file_sha(archive) == expected, "ZIP changed during extraction")
    return output, dataset


def audit(root, archive_sha256):
    root = safe(root)
    images = table(root / "manifest_images.csv")
    require(len(images) == 15, "Expected 15 images")
    paths = {}
    ids = set()
    hashes = set()
    roles = Counter()
    for row in images:
        p = relative(row["relative_path"])
        person = row["person_id"]
        split = row["split"]
        require(split in SPLITS and person in SPLITS[split], "Identity split mismatch")
        require(row["role"] in {"reference", "probe"}, "Unknown enrollment role")
        require(row["image_id"] not in ids and str(p) not in paths, "Duplicate image ID/path")
        path = safe(root / str(p))
        require(path.is_relative_to(root) and path.suffix.lower() == ".jpg", "Bad image path")
        actual = file_sha(path)
        require(
            actual == row["sha256"] and actual not in hashes, "Image checksum/duplicate mismatch"
        )
        roles[person, row["role"]] += 1
        ids.add(row["image_id"])
        hashes.add(actual)
        paths[str(p)] = row
    require(
        all(
            roles[p, "reference"] == 1 and roles[p, "probe"] == 2
            for p in set.union(*SPLITS.values())
        ),
        "Reference/probe counts mismatch",
    )
    actual = {str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()}
    expected = set(paths) | {
        "manifest_images.csv",
        "calibration_pairs.csv",
        "test_pairs.csv",
        "CONSENT.md",
    }
    require(actual == expected, "Unexpected/missing dataset files")
    pairs = []
    excluded = {}
    source_hashes = {}
    for split in SPLITS:
        csv_path = root / (split + "_pairs.csv")
        rows = table(csv_path)
        seen = set()
        pair_ids = set()
        selected = []
        for row in rows:
            require(row["protocol"] in {"ref_vs_probe", "all_pairs_extra"}, "Unknown pair protocol")
            a, b = row["image_a"], row["image_b"]
            require(a in paths and b in paths and a != b, "Missing/self pair")
            ia, ib = paths[a], paths[b]
            label = "same" if ia["person_id"] == ib["person_id"] else "diff"
            require(
                ia["split"] == ib["split"] == split
                and row["person_a"] == ia["person_id"]
                and row["person_b"] == ib["person_id"],
                "Pair identity/split mismatch",
            )
            require(
                row["label"] == ("1" if label == "same" else "0")
                and row["pair_type"] == ("genuine" if label == "same" else "impostor"),
                "Wrong label",
            )
            key = (row["protocol"], *sorted((a, b)))
            require(key not in seen and row["pair_id"] not in pair_ids, "Duplicate pair/ID")
            seen.add(key)
            pair_ids.add(row["pair_id"])
            if row["protocol"] == "ref_vs_probe":
                require(
                    ia["role"] == "reference" and ib["role"] == "probe", "Not reference vs probe"
                )
                selected.append(
                    {
                        "pair_id": split + ":" + row["pair_id"],
                        "source_pair_id": row["pair_id"],
                        "split": split,
                        "protocol": "ref_vs_probe",
                        "a": a,
                        "b": b,
                        "label": label,
                    }
                )
        require(dict(Counter(x["label"] for x in selected)) == COUNTS[split], "Pair count mismatch")
        pairs.extend(selected)
        excluded[split] = len(rows) - len(selected)
        source_hashes[csv_path.name] = file_sha(csv_path)
    for name in ["manifest_images.csv", "CONSENT.md"]:
        source_hashes[name] = file_sha(root / name)
    plan = {
        "schema_version": 1,
        "protocol": PROTOCOL,
        "identity_namespace": NAMESPACE,
        "source_archive_sha256": archive_sha256,
        "images": images,
        "pairs": pairs,
        "source_tables_sha256": source_hashes,
        "excluded_all_pairs_extra": excluded,
        "pair_generation": "Provided CSV, deterministic selection of protocol=ref_vs_probe; no resampling",
        "enrollment_policy": "one provided reference per identity; both reference/probe use production shared pipeline",
        "consent_status": "GROUP_DECLARATION_ONLY_REQUIRES_INDIVIDUAL_EVIDENCE_REVIEW",
    }
    validate_plan(plan)
    return plan


def validate_plan(plan):
    require(
        plan["protocol"] == PROTOCOL and plan["identity_namespace"] == NAMESPACE,
        "Wrong protocol/namespace",
    )
    images = {r["relative_path"]: r for r in plan["images"]}
    require(
        len(images) == 15 and len({r["sha256"] for r in images.values()}) == 15,
        "Image inventory invalid",
    )
    roles = Counter()
    for row in plan["images"]:
        relative(row["relative_path"])
        require(
            re.fullmatch(r"[A-Za-z0-9_-]+", row["image_id"])
            and re.fullmatch(r"[0-9a-f]{64}", row["sha256"]),
            "Unsafe image identity/hash",
        )
        require(
            row["split"] in SPLITS and row["person_id"] in SPLITS[row["split"]],
            "Image identity split mismatch",
        )
        roles[row["person_id"], row["role"]] += 1
    require(
        all(
            roles[p, "reference"] == 1 and roles[p, "probe"] == 2
            for p in set.union(*SPLITS.values())
        ),
        "Invalid enrollment inventory",
    )
    seen = set()
    ids = set()
    for row in plan["pairs"]:
        a, b = images[row["a"]], images[row["b"]]
        split = row["split"]
        require(
            split in SPLITS
            and a["person_id"] in SPLITS[split]
            and b["person_id"] in SPLITS[split]
            and a["split"] == b["split"] == split,
            "Cross-split pair",
        )
        require(
            a["role"] == "reference" and b["role"] == "probe" and row["protocol"] == "ref_vs_probe",
            "Wrong pair role",
        )
        require(
            row["label"] == ("same" if a["person_id"] == b["person_id"] else "diff"),
            "Wrong pair label",
        )
        key = tuple(sorted((row["a"], row["b"])))
        require(key not in seen and row["pair_id"] not in ids, "Duplicate official pair")
        seen.add(key)
        ids.add(row["pair_id"])
    for split in SPLITS:
        require(
            dict(Counter(r["label"] for r in plan["pairs"] if r["split"] == split))
            == COUNTS[split],
            "Incomplete fixed pairs",
        )


def score_pairs(plan, split, embed, match):
    """Production callables supplied only by real_score; tests inject synthetic functions."""
    validate_plan(plan)
    require(split in SPLITS, "Invalid split")
    index = {r["relative_path"]: r for r in plan["images"]}
    vectors = {}
    errors = {}
    timings = []
    rows = []
    for pair in [p for p in plan["pairs"] if p["split"] == split]:
        for name in (pair["a"], pair["b"]):
            if name in vectors or name in errors:
                continue
            start = time.perf_counter()
            try:
                vectors[name] = embed(index[name])
            except LookupError as exc:
                errors[name] = (
                    str(exc)
                    if str(exc) in {"FACE_NOT_DETECTED", "MULTIPLE_FACES"}
                    else "MODEL_ERROR"
                )
            except (OSError, ValueError):
                errors[name] = "DATA_ERROR"
            except RuntimeError:
                raise  # Runtime/model drift is fatal, not a successful rejection.
            except Exception:  # noqa: BLE001 -- retain attempted errors
                errors[name] = "MODEL_ERROR"
            timings.append(
                {
                    "image_id": index[name]["image_id"],
                    "seconds": time.perf_counter() - start,
                    "status": "ERROR" if name in errors else "OK",
                }
            )
        row = {
            **pair,
            "status": "ERROR",
            "score": None,
            "errors": [errors[n] for n in (pair["a"], pair["b"]) if n in errors],
        }
        if not row["errors"]:
            result = match(vectors[pair["a"]], vectors[pair["b"]])
            v = result.get("similarity")
            if (
                result.get("status") == "ok"
                and type(v) in (float, int)
                and math.isfinite(v)
                and -1 <= v <= 1
            ):
                row.update(status="OK", score=float(v))
            else:
                row["errors"] = ["MODEL_ERROR"]
        rows.append(row)
    times = sorted(r["seconds"] for r in timings)
    return {
        "protocol": PROTOCOL,
        "kind": split,
        "plan_sha256": digest(plan),
        "pairs": rows,
        "image_errors": errors,
        "image_timings": timings,
        "unique_images_attempted": len(timings),
        "latency_seconds": {
            "median": median(times) if times else None,
            "p95_nearest_rank": times[math.ceil(0.95 * len(times)) - 1] if times else None,
        },
        "latency_scope": "unique image extraction including pipeline contract checks; init/cache separately reported",
    }


def validate_scores(plan, run, split):
    validate_plan(plan)
    require(
        run["protocol"] == PROTOCOL and run["kind"] == split and run["plan_sha256"] == digest(plan),
        "Wrong split/provenance",
    )
    expected = {r["pair_id"]: r for r in plan["pairs"] if r["split"] == split}
    seen = set()
    for row in run["pairs"]:
        require(
            row["pair_id"] in expected
            and row["pair_id"] not in seen
            and all(row[k] == v for k, v in expected[row["pair_id"]].items()),
            "Pair score provenance mismatch",
        )
        seen.add(row["pair_id"])
        require(
            (
                row["status"] == "OK"
                and type(row["score"]) in (int, float)
                and math.isfinite(row["score"])
                and -1 <= row["score"] <= 1
                and not row["errors"]
            )
            or (row["status"] == "ERROR" and row["score"] is None and bool(row["errors"])),
            "Invalid score/error",
        )
    require(seen == set(expected), "Missing attempts")


def validate_execution(plan, run, receipt, scores_file_sha256, split):
    """A complete, byte-bound execution must precede metric/threshold consumption."""
    validate_scores(plan, run, split)
    require(
        receipt["schema_version"] == EXECUTION_SCHEMA
        and receipt["status"] == SUCCESS
        and receipt["mode"] == "score"
        and receipt["split"] == split
        and receipt["scores_file_sha256"] == scores_file_sha256
        and receipt["scores_content_sha256"] == digest(run)
        and re.fullmatch(r"[0-9a-f]{64}", scores_file_sha256)
        and receipt["plan_sha256"] == digest(plan)
        and receipt["runtime_sha256"] == run["runtime_sha256"]
        and receipt["authorization_sha256"] == run["authorization_sha256"]
        and receipt["runtime_receipt_sha256"] == run["runtime_receipt_sha256"]
        and receipt["runtime_identity_sha256"] == run["runtime_identity_sha256"]
        and receipt["evaluator_sha256"] == run["evaluator_sha256"],
        "Missing/failed/mismatched execution receipt",
    )
    require(
        split != "test" or receipt["threshold_binding"] == run["threshold_binding"],
        "Execution threshold binding mismatch",
    )


def load_execution(plan, scores_path, receipt_path, receipt_sha256, split):
    require(file_sha(safe(receipt_path)) == receipt_sha256, "Execution receipt hash mismatch")
    receipt = load(receipt_path)
    require(
        receipt["schema_version"] == EXECUTION_SCHEMA
        and receipt["status"] == SUCCESS
        and receipt["mode"] == "score"
        and receipt["split"] == split
        and receipt["plan_sha256"] == digest(plan),
        "Wrong/failed execution; scores payload not read",
    )
    scores_sha = file_sha(safe(scores_path))
    require(receipt["scores_file_sha256"] == scores_sha, "Scores file hash mismatch")
    run = load(scores_path)
    validate_execution(plan, run, receipt, scores_sha, split)
    require(file_sha(safe(scores_path)) == scores_sha, "Scores changed while reading")
    require(file_sha(safe(receipt_path)) == receipt_sha256, "Receipt changed while reading")
    return run, receipt, scores_sha


def calibrate_pairs(plan, run, *, receipt, scores_file_sha256):
    validate_execution(plan, run, receipt, scores_file_sha256, "calibration")
    validate_scores(plan, run, "calibration")
    good = [r for r in run["pairs"] if r["status"] == "OK"]
    require(len(good) == 8, "Calibration incomplete; preserve errors, no threshold proposal")
    rows = [{"grid_index": k, **metrics(run, t)} for k, t in enumerate(threshold_grid())]
    ranking = sorted(
        [r for r in rows if r["far"]["count"] == 0],
        key=lambda r: (r["frr"]["count"], -r["grid_index"]),
    )
    chosen = ranking[0] if ranking else None
    return {
        "status": "PROPOSAL_ONLY_NOT_LOCKED" if chosen else "CALIBRATION_FAILED",
        "failure_reason": None if chosen else "NO_GRID_THRESHOLD_WITH_CALIBRATION_FAR_ZERO",
        "threshold": chosen["threshold"] if chosen else None,
        "grid_index": chosen["grid_index"] if chosen else None,
        "plan_sha256": digest(plan),
        "calibration_scores_sha256": digest(run),
        "calibration_scores_file_sha256": scores_file_sha256,
        "execution_receipt_sha256": digest(receipt),
        "runtime_sha256": run["runtime_sha256"],
        "selection_policy": SELECTION_POLICY,
        "selection": "k/200, k=0..200; FAR=0, minimum FRR, highest threshold; score>=threshold",
        "grid_results": rows,
        "ranking": ranking,
        "metrics": chosen,
        "production_approved": False,
        "test_scores_used": False,
    }


def check_lock(plan, lock, proposal, runtime_sha256):
    require(
        lock["status"] == "APPROVED_EVALUATION_ONLY"
        and proposal["status"] == "PROPOSAL_ONLY_NOT_LOCKED"
        and proposal["selection_policy"] == SELECTION_POLICY
        and type(proposal["grid_index"]) is int
        and 0 <= proposal["grid_index"] <= 200
        and proposal["threshold"] == proposal["grid_index"] / 200
        and proposal["test_scores_used"] is False
        and lock["plan_sha256"] == digest(plan)
        and lock["proposal_sha256"] == digest(proposal)
        and lock["runtime_sha256"] == runtime_sha256
        and proposal["plan_sha256"] == digest(plan)
        and proposal["runtime_sha256"] == runtime_sha256
        and lock["threshold"] == proposal["threshold"]
        and lock["owner"] != lock["reviewer"]
        and lock["owner"]
        and lock["reviewer"]
        and lock["evidence_ref"]
        and lock["locked_at"],
        "Threshold not independently reviewed/locked",
    )
    require(
        type(lock["threshold"]) in (float, int)
        and math.isfinite(lock["threshold"])
        and -1 <= lock["threshold"] <= 1,
        "Invalid threshold",
    )


def evaluate_test(plan, run, lock, proposal, *, receipt, scores_file_sha256, binding):
    validate_execution(plan, run, receipt, scores_file_sha256, "test")
    require(run["threshold_binding"] == binding, "Approved threshold binding mismatch")
    validate_scores(plan, run, "test")
    check_lock(plan, lock, proposal, run["runtime_sha256"])
    require(run["threshold_lock_sha256"] == digest(lock), "Wrong threshold lock")
    result = metrics(run, lock["threshold"])
    complete = all(r["status"] == "OK" for r in run["pairs"])
    return {
        "status": "EVALUATED_NOT_PRODUCTION_APPROVAL",
        "metrics": result,
        "coverage_complete": complete,
        "KPI_met_on_complete_test": bool(
            complete and result["far"]["count"] == 0 and result["frr"]["rate"] <= 0.1
        ),
        "plan_sha256": digest(plan),
        "test_scores_sha256": digest(run),
        "threshold_lock_sha256": digest(lock),
        "latency_seconds": run.get("latency_seconds"),
        "image_errors": run.get("image_errors"),
        "production_approved": False,
        "note": "Wilson intervals are descriptive; shared references/probes and only 3 test identities limit independence/generalization.",
    }


def rights_gate(auth_path, auth_sha, plan, split):
    require(file_sha(safe(auth_path)) == auth_sha, "Authorization checksum mismatch")
    auth = load(auth_path)
    require(
        auth["approved"] is True
        and auth["purpose"] == "FACE_" + split.upper() + "_SCORES"
        and auth["plan_sha256"] == digest(plan)
        and auth["reviewer"]
        and auth["evidence_ref"],
        "Scoring not authorized",
    )
    for kind in ["dataset_rights", "weights_rights"]:
        spec = auth[kind]
        require(file_sha(safe(spec["path"])) == spec["sha256"], "Rights evidence hash mismatch")
        doc = load(spec["path"])
        require(
            doc["approved"] is True and doc["reviewer"] and doc["evidence_ref"] and doc["scope"],
            "Rights review missing",
        )
        require(
            doc["artifact_sha256"]
            == (plan["source_archive_sha256"] if kind == "dataset_rights" else ARCFACE_SHA),
            "Rights not bound to artifact",
        )
    return auth


def approved_runtime(contract, auth):
    """Exact identity/version from the configured approved v2 receipt, no version allowlist."""
    from kiosk_ai.face.runtime_identity import approved_receipt

    spec = auth["approved_runtime_receipt"]
    path = safe(spec["path"])
    require(
        path == safe(os.environ.get("EGATE_RUNTIME_RECEIPT", ""))
        and file_sha(path) == spec["sha256"],
        "Missing/wrong approved runtime receipt",
    )
    receipt, pin = approved_receipt()
    execution = contract["execution_contract"]
    identity = receipt["runtime_identity"]
    require(
        pin == spec["sha256"] == contract["supply_chain_receipt_sha256"]
        and execution["runtime_identity"] == identity
        and execution["versions"] == {n: r["version"] for n, r in identity["distributions"].items()}
        and auth["runtime_identity_sha256"] == digest(identity)
        and auth["runtime_sha256"] == digest(contract),
        "Exact approved runtime/version/identity mismatch",
    )
    return pin, digest(identity)


def pinned(spec):
    path = safe(spec["path"])
    require(file_sha(path) == spec["sha256"], "Approved artifact hash mismatch")
    return load(path)


def approved_threshold(auth, plan, lock_path, proposal_path, runtime_sha256):
    """Acyclic: proposal -> reviewed lock -> approval -> separate test authorization."""
    require(
        safe(lock_path) == safe(auth["threshold_lock"]["path"])
        and safe(proposal_path) == safe(auth["threshold_proposal"]["path"]),
        "Test authorization pins different threshold artifacts",
    )
    lock = pinned(auth["threshold_lock"])
    proposal = pinned(auth["threshold_proposal"])
    approval = pinned(auth["threshold_approval"])
    check_lock(plan, lock, proposal, runtime_sha256)
    binding = {
        "lock_file_sha256": auth["threshold_lock"]["sha256"],
        "proposal_file_sha256": auth["threshold_proposal"]["sha256"],
        "approval_file_sha256": auth["threshold_approval"]["sha256"],
    }
    require(
        approval["status"] == "APPROVED"
        and approval["scope"] == "FACE_THRESHOLD_TEST_LOCK"
        and approval["reviewer"] == lock["reviewer"]
        and approval["decision_ref"]
        and approval["approved_at"]
        and approval["plan_sha256"] == digest(plan)
        and approval["runtime_sha256"] == runtime_sha256
        and approval["lock_file_sha256"] == binding["lock_file_sha256"]
        and approval["proposal_file_sha256"] == binding["proposal_file_sha256"],
        "Threshold lacks matching independent reviewer approval",
    )
    return lock, proposal, binding


def _real_score(
    plan, root, model_home, split, auth_path, auth_sha, output, lock=None, proposal=None
):
    """Never called on real data until rights/runtime/lock/OS network gates pass."""
    validate_plan(plan)
    auth = rights_gate(auth_path, auth_sha, plan, split)
    require(
        sys.platform == "linux" and {name for _, name in socket.if_nameindex()} == {"lo"},
        "Offline OS network namespace required",
    )
    import resource  # Linux-only inference branch; audit/metrics do not require this module.

    os.environ["DEEPFACE_HOME"] = str(safe(model_home))
    os.environ["DEEPFACE_BACKEND_ENGINE"] = "tensorflow"
    os.environ["TF_USE_LEGACY_KERAS"] = "1"
    from kiosk_ai.face.provenance import runtime_contract, save_reference

    contract = runtime_contract(model_home=safe(model_home))
    evaluator_sha = file_sha(Path(__file__))
    runtime_sha = digest(contract)
    require(
        contract["execution_contract"]["weights"]["arcface_weights.h5"] == ARCFACE_SHA,
        "Unexpected ArcFace weights",
    )
    receipt_pin, identity_sha = approved_runtime(contract, auth)
    binding = None
    if split == "test":
        lock, proposal, binding = approved_threshold(auth, plan, lock, proposal, runtime_sha)
    root = safe(root)
    output = safe(output)
    require(
        not output.is_relative_to(root) and not root.is_relative_to(output),
        "Output overlaps dataset",
    )
    output = fresh(output)

    def check():
        try:
            if file_sha(Path(__file__)) != evaluator_sha:
                raise ValueError("evaluator source drift")
            if file_sha(safe(auth_path)) != auth_sha:
                raise ValueError("authorization drift")
            for key in ("dataset_rights", "weights_rights"):
                spec = auth[key]
                if file_sha(safe(spec["path"])) != spec["sha256"]:
                    raise ValueError("rights evidence drift")
            if runtime_contract(model_home=safe(model_home)) != contract:
                raise ValueError("contract drift")
            approved_runtime(contract, auth)
            if binding is not None:
                for key in ("threshold_lock", "threshold_proposal", "threshold_approval"):
                    pinned(auth[key])
            for name, h in plan["source_tables_sha256"].items():
                if file_sha(safe(root / name)) != h:
                    raise ValueError("dataset table drift")
        except Exception as exc:
            raise RuntimeChangedError("MODEL_ERROR: runtime/input provenance drift") from exc

    check()
    from kiosk_ai.face.embedder import warmup_face_model
    from kiosk_ai.face.matcher import verify_match
    from kiosk_ai.face.shared import extract_face_embedding

    init = time.perf_counter()
    warmup_face_model()
    initialization = time.perf_counter() - init
    cache = output / "embedding-staging"
    cache.mkdir(mode=0o700)

    def embed(row):
        import cv2

        check()
        path = safe(root / row["relative_path"])
        if file_sha(path) != row["sha256"]:
            raise RuntimeChangedError("Input hash mismatch; run aborted")
        image = cv2.imread(str(path), cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError("Image decode error")
        try:
            vector = extract_face_embedding(image)
        except Exception:
            check()
            raise
        check()
        if file_sha(path) != row["sha256"]:
            raise RuntimeChangedError("Input changed during extraction")
        save_reference(cache / (row["image_id"] + ".npy"), vector, contract)
        return vector

    def checked_match(a, b):
        check()
        result = verify_match(a, b)
        check()
        return result

    run = score_pairs(plan, split, embed, checked_match)
    check()
    run.update(
        runtime_sha256=runtime_sha,
        runtime_contract=contract,
        initialization_seconds=initialization,
        authorization_sha256=auth_sha,
        enrollment_policy=plan["enrollment_policy"],
        evaluator_sha256=evaluator_sha,
        runtime_receipt_sha256=receipt_pin,
        runtime_identity_sha256=identity_sha,
        peak_process_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
    )
    if lock:
        run["threshold_lock_sha256"] = digest(lock)
        run["threshold_binding"] = binding
    # Cache generation is not reusable/published unless the final runtime check passed.
    cache.rename(output / "embeddings-verified")
    write(output / "scores.json", run)
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(
        stream, fieldnames=["pair_id", "split", "label", "status", "score", "errors"]
    )
    writer.writeheader()
    for row in run["pairs"]:
        writer.writerow(
            {k: json.dumps(row[k]) if k == "errors" else row[k] for k in writer.fieldnames}
        )
    write(output / "scores.csv", stream.getvalue().encode())
    return run


def real_score(
    plan, root, model_home, split, auth_path, auth_sha, output, lock=None, proposal=None
):
    """Publish a terminal receipt; partial output is never a successful benchmark."""
    started = datetime.now(UTC).isoformat()
    output = safe(output)
    require(not output.exists(), "Output already exists")
    try:
        run = _real_score(
            plan, root, model_home, split, auth_path, auth_sha, output, lock, proposal
        )
    except Exception as exc:
        if output.is_dir():
            write(
                output / "execution-receipt.json",
                {
                    "status": "FAILED_NOT_A_VALID_BENCHMARK",
                    "split": split,
                    "started_at": started,
                    "ended_at": datetime.now(UTC).isoformat(),
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                    "automatic_retry": False,
                },
            )
        raise
    write(
        output / "execution-receipt.json",
        {
            "schema_version": EXECUTION_SCHEMA,
            "status": SUCCESS,
            "mode": "score",
            "split": split,
            "started_at": started,
            "ended_at": datetime.now(UTC).isoformat(),
            "scores_file_sha256": file_sha(output / "scores.json"),
            "scores_content_sha256": digest(run),
            "runtime_sha256": run["runtime_sha256"],
            "plan_sha256": run["plan_sha256"],
            "authorization_sha256": run["authorization_sha256"],
            "runtime_receipt_sha256": run["runtime_receipt_sha256"],
            "runtime_identity_sha256": run["runtime_identity_sha256"],
            "evaluator_sha256": run["evaluator_sha256"],
            "threshold_binding": run.get("threshold_binding"),
            "automatic_retry": False,
        },
    )
    return run


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    s = p.add_subparsers(dest="command", required=True)
    a = s.add_parser("audit")
    a.add_argument("--archive", type=Path, required=True)
    a.add_argument("--archive-sha256", required=True)
    a.add_argument("--output", type=Path, required=True)
    for name in ["score", "calibrate", "evaluate"]:
        a = s.add_parser(name)
        a.add_argument("--plan", type=Path, required=True)
        a.add_argument("--output", type=Path, required=True)
        if name == "score":
            for n in ["dataset-root", "model-home", "authorization"]:
                a.add_argument("--" + n, type=Path, required=True)
            a.add_argument("--authorization-sha256", required=True)
            a.add_argument("--split", choices=list(SPLITS), required=True)
        else:
            a.add_argument("--scores", type=Path, required=True)
            a.add_argument("--execution-receipt", type=Path, required=True)
            a.add_argument("--execution-receipt-sha256", required=True)
        if name == "evaluate":
            a.add_argument("--authorization", type=Path, required=True)
            a.add_argument("--authorization-sha256", required=True)
        if name in ["score", "evaluate"]:
            a.add_argument("--threshold-lock", type=Path)
            a.add_argument("--proposal", type=Path)
    x = p.parse_args(argv)
    try:
        if x.command == "audit":
            out, root = unpack(x.archive, x.archive_sha256, x.output)
            plan = audit(root, x.archive_sha256)
            write(out / "plan.json", plan)
            write(
                out / "dataset-audit.json",
                {
                    "status": "PASS_TECHNICAL_NOT_RIGHTS_APPROVAL",
                    "archive_sha256": x.archive_sha256,
                    "images": 15,
                    "unique_byte_hashes": 15,
                    "identities": 5,
                    "official_pair_counts": COUNTS,
                    "excluded_all_pairs_extra": plan["excluded_all_pairs_extra"],
                    "plan_sha256": digest(plan),
                    "namespace": NAMESPACE,
                    "consent": "GROUP_DECLARATION_NOT_INDIVIDUAL_SIGNATURES",
                },
            )
        elif x.command == "score":
            real_score(
                load(x.plan),
                x.dataset_root,
                x.model_home,
                x.split,
                x.authorization,
                x.authorization_sha256,
                x.output,
                x.threshold_lock,
                x.proposal,
            )
        else:
            plan = load(x.plan)
            split = "calibration" if x.command == "calibrate" else "test"
            if split == "test":
                auth = rights_gate(x.authorization, x.authorization_sha256, plan, "test")
                lock, proposal, binding = approved_threshold(
                    auth, plan, x.threshold_lock, x.proposal, auth["runtime_sha256"]
                )
            run, receipt, scores_sha = load_execution(
                plan, x.scores, x.execution_receipt, x.execution_receipt_sha256, split
            )
            if x.command == "calibrate":
                result = calibrate_pairs(plan, run, receipt=receipt, scores_file_sha256=scores_sha)
            else:
                require(
                    run["authorization_sha256"] == x.authorization_sha256,
                    "Scores came from another authorization",
                )
                approved_runtime(run["runtime_contract"], auth)
                result = evaluate_test(
                    plan,
                    run,
                    lock,
                    proposal,
                    receipt=receipt,
                    scores_file_sha256=scores_sha,
                    binding=binding,
                )
            report_file(x.output, result)
            if result.get("status") == "CALIBRATION_FAILED":
                return 1
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        p.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
