"""Guarded fixed-candidate evaluation. No authority is implied by local JSON/checksums."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import os
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from experiments.liveness_calibration_grid import code_fingerprint, load_json, no_symlinks
from kiosk_ai.liveness.audit import audit_dataset
from kiosk_ai.liveness.checker import LivenessConfig, evaluate_ear_series

PARAMETERS = {
    "ear_threshold": 0.18,
    "min_consecutive_frames": 2,
    "min_blinks": 1,
    "min_valid_frames": 20,
}
SLOTS = {
    "S01": ("P05", "spoof_print"),
    "S02": ("P05", "spoof_screen"),
    "S03": ("P06", "spoof_print"),
    "S04": ("P06", "spoof_screen"),
    "S05": ("P05", "spoof_print"),
    "S06": ("P05", "spoof_print"),
    "S07": ("P05", "spoof_screen"),
    "S08": ("P06", "spoof_print"),
    "S09": ("P06", "spoof_screen"),
    "S10": ("P06", "spoof_screen"),
}
REVIEW_SCOPES = {
    "consent": "COLLECTION_EVALUATION_AND_SPOOF_IMAGE_RIGHTS",
    "mapping": "P05_P06_DISTINCT_FROM_P01_P04",
    "admissibility": "INDEPENDENT_TEST_WITH_DISCLOSED_LIMITATIONS",
    "conditions": "FIXED_TRIAL_LABELS_AND_PROTOCOL_CONDITIONS",
}
REVIEW_KINDS = tuple(REVIEW_SCOPES)
SCHEMA_VERSION = 2


class Blocked(ValueError):
    """A mandatory evidence/integrity gate has not passed."""


def require(condition, message):
    if not condition:
        raise Blocked(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read(path):
    path = Path(path)
    require(path.is_absolute() and ".." not in path.parts, "Absolute non-traversing path required")
    no_symlinks(path)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as stream:
        return stream.read()


def aware(value):
    try:
        return datetime.fromisoformat(value).utcoffset() is not None
    except (TypeError, ValueError):
        return False


def write(path, data):
    raw = (
        data
        if isinstance(data, bytes)
        else (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()
    )
    with os.fdopen(
        os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), "wb"
    ) as stream:
        stream.write(raw)


def csv_rows(raw):
    reader = csv.DictReader(io.StringIO(raw.decode(), newline=""), strict=True)
    require(
        reader.fieldnames and len(reader.fieldnames) == len(set(reader.fieldnames)),
        "Missing/duplicate CSV header",
    )
    rows = list(reader)
    require(
        all(None not in r and all(v is not None for v in r.values()) for r in rows),
        "Malformed CSV row",
    )
    return rows


def csv_bytes(rows):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode()


def wilson(successes, total):
    if not total:
        return None
    z = 1.959963984540054
    p = successes / total
    scale = 1 + z * z / total
    center = (p + z * z / (2 * total)) / scale
    margin = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / scale
    return [max(0.0, center - margin), min(1.0, center + margin)]


def metrics(rows, complete):
    counts = Counter(r["status"] for r in rows)
    complete = bool(complete and not counts["ERROR"] and not counts["NOT_EXECUTED"])
    n = len(rows)
    attempted = n - counts["NOT_EXECUTED"]
    decided = counts["PASS"] + counts["FAIL"]
    rate = lambda numerator: numerator / n if n else None
    return {
        "frozen_trials": n,
        "attempted": attempted,
        "decided": decided,
        "blocked": counts["FAIL"],
        "accepted": counts["PASS"],
        "insufficient": counts["INSUFFICIENT_DATA"],
        "error": counts["ERROR"],
        "not_executed": counts["NOT_EXECUTED"],
        "coverage": rate(decided),
        "spoof_block_rate_all_frozen_trials": rate(counts["FAIL"]),
        "spoof_acceptance_all_frozen_trials": rate(counts["PASS"]),
        "execution_complete": complete,
        "KPI_met": (counts["FAIL"] / n >= 0.9) if complete and n >= 10 else None,
        "block_rate_Wilson_CI95_descriptive": wilson(counts["FAIL"], n) if complete else None,
        "live_FRR": None,
        "limitations": "Spoof-only; clustered repeat trials; CI is descriptive, not proof of independence",
    }


class Evidence:
    """Hash-bound byte snapshot; validation never substitutes for authenticated review."""

    def __init__(self):
        self.snapshot = {}

    def pinned(self, path, expected):
        raw = read(path)
        require(digest(raw) == expected, "SHA256 mismatch")
        require(
            str(path) not in self.snapshot or self.snapshot[str(path)] == raw,
            "Artifact changed between pinned reads",
        )
        self.snapshot[str(path)] = raw
        return raw

    def document(self, spec):
        return load_json(self.pinned(Path(spec["path"]), spec["sha256"]))

    def check(self):
        require(
            all(read(Path(p)) == raw for p, raw in self.snapshot.items()),
            "Artifact drift during execution",
        )


def require_review(review, kind, binding, protocol):
    require(
        review["kind"] == kind
        and review["decision"] == "APPROVED"
        and review["reviewer"] == protocol["reviewer"]
        and review["binding"] == binding
        and aware(review["reviewed_at"])
        and review["evidence_ref"].strip(),
        "Missing explicit reviewer approval",
    )


def validate(
    protocol_path,
    protocol_sha256,
    lock_path,
    lock_sha256,
    manifest_path,
    manifest_sha256,
    authorization,
    mode,
):
    evidence = Evidence()
    protocol = evidence.document({"path": str(protocol_path), "sha256": protocol_sha256})
    lock = evidence.document({"path": str(lock_path), "sha256": lock_sha256})
    manifest = evidence.document({"path": str(manifest_path), "sha256": manifest_sha256})
    require(
        protocol["status"] == "APPROVED"
        and protocol["purpose"] == "LIVENESS_HOLDOUT_TEST"
        and protocol["schema_version"] == SCHEMA_VERSION
        and "approvals" not in protocol,
        "Test protocol not approved",
    )
    require(
        protocol["candidate_lock_sha256"] == lock_sha256
        and protocol["test_manifest_sha256"] == manifest_sha256,
        "Protocol pin mismatch",
    )
    require(
        lock["candidate_id"] == 25
        and lock["parameters"] == PARAMETERS
        and lock["official_candidate_locked"] is True
        and lock["lock_scope"] == "EVALUATION_CANDIDATE_ONLY",
        "Wrong candidate lock",
    )
    require(protocol["parameters"] == PARAMETERS, "Candidate overrides forbidden")
    require(protocol["full_csv"] is True, "Full CSV required")
    expected_wrapper = digest(Path(__file__).read_bytes())
    require(protocol["wrapper_sha256"] == expected_wrapper, "Wrapper fingerprint mismatch")
    calibration = evidence.pinned(
        Path(protocol["calibration_protocol"]["path"]), lock["signed_protocol"]["H_final"]
    )
    require(protocol["calibration_protocol"]["sha256"] == digest(calibration), "H_final mismatch")
    require(
        protocol["code_fingerprint"]
        == lock["provenance"]["code_fingerprint"]
        == code_fingerprint(),
        "Source fingerprint mismatch",
    )
    evidence.pinned(Path(protocol["model_path"]), lock["provenance"]["model_binary_sha256"])
    rows = manifest["runs"]
    require(len(rows) == 10 and {r["slot"] for r in rows} == set(SLOTS), "Exactly S01-S10 required")
    require(len({r["run_id"] for r in rows}) == 10, "Duplicate run IDs")
    for row in rows:
        require(
            (row["participant"], row["scenario"]) == SLOTS[row["slot"]],
            "Participant/label mismatch",
        )
        require(row["run_id"] and all(c.isalnum() or c in "_-" for c in row["run_id"]), "Unsafe ID")
    ids = sorted(r["run_id"] for r in rows)
    # Independent native-audit and scoring permissions, bound to this execution protocol.
    scopes = ["EVIDENCE_PREPARATION_ONLY"] if mode == "prepare" else ["NATIVE_AUDIT_ONLY"]
    if mode == "score":
        scopes.append("SCORING_ONLY")
    grants = {}
    for scope in scopes:
        grant = evidence.document(authorization[scope])
        require(
            grant["scope"] == scope
            and grant["authorized"] is True
            and grant["reviewer"] == protocol["reviewer"]
            and grant["executor"] == protocol["executor"]
            and grant["protocol_sha256"] == protocol_sha256
            and grant["candidate_lock_sha256"] == lock_sha256
            and grant["test_manifest_sha256"] == manifest_sha256
            and aware(grant["authorized_at"])
            and grant["evidence_ref"].strip(),
            "Missing/wrong-gate authorization",
        )
        grants[scope] = grant
    binding = {
        "candidate_id": 25,
        "parameters": PARAMETERS,
        "protocol_sha256": protocol_sha256,
        "candidate_lock_sha256": lock_sha256,
        "test_manifest_sha256": manifest_sha256,
        "calibration_H_final": digest(calibration),
        "code_fingerprint": code_fingerprint(),
        "model_binary_sha256": lock["provenance"]["model_binary_sha256"],
        "wrapper_sha256": expected_wrapper,
        "wrapper_schema_version": SCHEMA_VERSION,
        "run_ids": ids,
    }
    lineage = {}
    prepared = None
    prior_audit = None
    if mode != "prepare":
        native_grant = grants["NATIVE_AUDIT_ONLY"]
        prepared = evidence.document(native_grant["native_evidence"])
        require(
            prepared["schema_version"] == SCHEMA_VERSION
            and prepared["status"] == "EVIDENCE_PREPARED_NOT_APPROVED"
            and prepared["binding"] == binding
            and prepared["scorer_calls"] == 0
            and prepared["native_audit_calls"] == 0,
            "Invalid evidence preparation artifact",
        )
        preparation_spec = native_grant["preparation_authorization"]
        preparation_grant = evidence.document(preparation_spec)
        require(
            prepared["preparation_authorization_sha256"] == preparation_spec["sha256"]
            and preparation_grant["scope"] == "EVIDENCE_PREPARATION_ONLY"
            and preparation_grant["authorized"] is True
            and preparation_grant["reviewer"] == protocol["reviewer"]
            and preparation_grant["executor"] == protocol["executor"]
            and preparation_grant["protocol_sha256"] == protocol_sha256
            and preparation_grant["candidate_lock_sha256"] == lock_sha256
            and preparation_grant["test_manifest_sha256"] == manifest_sha256
            and aware(preparation_grant["authorized_at"])
            and preparation_grant["evidence_ref"].strip(),
            "Missing preparation authorization lineage",
        )
        review = evidence.document(native_grant["native_evidence_review"])
        require_review(review, "NATIVE_EVIDENCE_APPROVAL", binding, protocol)
        require(
            review["native_evidence_sha256"] == native_grant["native_evidence"]["sha256"]
            and review["approved_runs_sha256"] == native_grant["approvals"]["sha256"],
            "Native evidence approval lineage mismatch",
        )
        lineage = {
            "preparation_authorization_sha256": preparation_spec["sha256"],
            "native_evidence_sha256": native_grant["native_evidence"]["sha256"],
            "native_evidence_review_sha256": native_grant["native_evidence_review"]["sha256"],
            "approved_runs_sha256": native_grant["approvals"]["sha256"],
            "audit_authorization_sha256": authorization["NATIVE_AUDIT_ONLY"]["sha256"],
        }
        if mode == "score":
            grant = grants["SCORING_ONLY"]
            prior_audit = evidence.document(grant["audit_receipt"])
            require(
                prior_audit["schema_version"] == SCHEMA_VERSION
                and prior_audit["status"] == "NATIVE_AUDIT_PASS_NOT_SCORED"
                and prior_audit["mode"] == "audit"
                and type(prior_audit["scorer_calls"]) is int
                and prior_audit["scorer_calls"] == 0
                and type(prior_audit["native_audit_calls"]) is int
                and prior_audit["exit_code"] == 0
                and prior_audit["native_audit_calls"] == 1
                and prior_audit["native_audit_pass"] is True
                and prior_audit["binding"] == binding
                and prior_audit["wrapper_sha256"] == expected_wrapper
                and prior_audit["requested_pins"]
                == {
                    "protocol_sha256": protocol_sha256,
                    "lock_sha256": lock_sha256,
                    "manifest_sha256": manifest_sha256,
                }
                and prior_audit["native_lineage"] == lineage
                and prior_audit["native_view_files_sha256"]
                == {
                    **prepared["native_view_files_sha256"],
                    "approved_runs.csv": native_grant["approvals"]["sha256"],
                },
                "Prior audit-only receipt does not match approved execution",
            )
            sample_spec = prior_audit["audited_samples"]
            require(
                isinstance(sample_spec, dict)
                and set(sample_spec) == {"path", "sha256"}
                and isinstance(sample_spec["path"], str)
                and Path(sample_spec["path"]).is_absolute()
                and ".." not in Path(sample_spec["path"]).parts
                and isinstance(sample_spec["sha256"], str)
                and len(sample_spec["sha256"]) == 64
                and all(c in "0123456789abcdef" for c in sample_spec["sha256"]),
                "Invalid audited samples reference in prior receipt",
            )
            receipt_review = evidence.document(grant["audit_receipt_review"])
            require_review(receipt_review, "NATIVE_AUDIT_RECEIPT_APPROVAL", binding, protocol)
            require(
                receipt_review["audit_receipt_sha256"] == grant["audit_receipt"]["sha256"]
                and receipt_review["native_lineage"] == lineage,
                "Receipt reviewer approval does not match receipt hash/lineage",
            )
            require(
                aware(prior_audit["finished_at"])
                and datetime.fromisoformat(prior_audit["finished_at"])
                <= datetime.fromisoformat(receipt_review["reviewed_at"])
                <= datetime.fromisoformat(grant["authorized_at"]),
                "Receipt review/scoring authorization precedes audit",
            )
    for kind in REVIEW_KINDS:
        review = evidence.document(protocol["reviews"][kind])
        require(
            review["kind"] == kind
            and review["scope"] == REVIEW_SCOPES[kind]
            and review["decision"] == "APPROVED"
            and review["reviewer"] == protocol["reviewer"]
            and review["test_manifest_sha256"] == manifest_sha256
            and sorted(review["run_ids"]) == ids
            and aware(review["reviewed_at"])
            and review["evidence_ref"].strip(),
            "Consent/mapping/admissibility/condition review missing",
        )
    require(
        protocol["reviewer"] == "HoangAnhAn04" and protocol["executor"] == "trannam1084",
        "Unexpected actors",
    )
    plan_raw = evidence.pinned(Path(protocol["plan"]["path"]), protocol["plan"]["sha256"])
    approvals_raw = None
    plan = csv_rows(plan_raw)
    require(
        len(plan) == 10
        and sorted(r["run_id"] for r in plan) == ids
        and all(r["status"] == "DONE" for r in plan),
        "Missing/extra/unreviewed plan slots",
    )
    if mode != "prepare":
        spec = grants["NATIVE_AUDIT_ONLY"]["approvals"]
        approvals_raw = evidence.pinned(Path(spec["path"]), spec["sha256"])
        approvals = csv_rows(approvals_raw)
        require(
            len(approvals) == 10
            and sorted(r["run_id"] for r in approvals) == ids
            and all(
                r["decision"] == "APPROVED"
                and r["reviewer"] == protocol["reviewer"]
                and aware(r["reviewed_at"])
                for r in approvals
            ),
            "Unapproved/extra/missing trials",
        )
    for row in rows:
        slot = next(p for p in plan if p["run_id"] == row["run_id"])
        require(
            (slot["participant"], slot["scenario"]) == SLOTS[row["slot"]], "Review plan mismatch"
        )
    # No raw input is opened before BOTH requested-mode authorization checks above pass.
    inputs = manifest["input_files_sha256"]
    require(len(inputs) == 40, "Exactly 40 source artifacts required")
    registry = []
    frames = {}
    allowed_paths = set()
    frame_hashes = []
    for row in sorted(rows, key=lambda r: r["slot"]):
        directory = Path(row["source_directory"])
        rid = row["run_id"]
        expected = {rid + ".csv", rid + ".capture.json", "runs.csv", "collection_receipt.json"}
        require(set(row["files"]) == expected, "Unexpected source files")
        for name in expected:
            spec = row["files"][name]
            path = directory / name
            require(
                spec["path"] == str(path) and inputs.get(str(path)) == spec["sha256"],
                "Frozen input path/hash mismatch",
            )
            evidence.pinned(path, spec["sha256"])
            allowed_paths.add(str(path))
        reg = csv_rows(evidence.snapshot[str(directory / "runs.csv")])
        require(
            len(reg) == 1
            and reg[0]["run_id"] == rid
            and reg[0]["participant"] == row["participant"]
            and reg[0]["scenario"] == row["scenario"]
            and reg[0]["model_sha256"] == lock["provenance"]["model_binary_sha256"],
            "Registry mismatch",
        )
        receipt = load_json(evidence.snapshot[str(directory / "collection_receipt.json")])
        require(
            receipt["run_id"] == rid
            and set(receipt["files_sha256"]) == expected - {"collection_receipt.json"},
            "Capture receipt mismatch",
        )
        require(
            all(
                receipt["files_sha256"][n] == inputs[str(directory / n)]
                for n in receipt["files_sha256"]
            ),
            "Capture receipt checksum mismatch",
        )
        registry.extend(reg)
        for name in (rid + ".csv", rid + ".capture.json"):
            frames[name] = evidence.snapshot[str(directory / name)]
        frame_hashes.append(digest(frames[rid + ".csv"]))
    require(
        allowed_paths == set(inputs) and len(set(frame_hashes)) == 10,
        "Extra input or duplicate frame bytes",
    )
    native_files = {
        **frames,
        "runs.csv": csv_bytes(registry),
        "collection_plan_60.csv": plan_raw,
        "excluded_runs.csv": b"run_id,reason\n",
    }
    native_hashes = {name: digest(raw) for name, raw in native_files.items()}
    technical = []
    for run in registry:
        slot = next(p for p in plan if p["run_id"] == run["run_id"])
        record = {
            "run": run,
            "slot": slot,
            "frames_sha256": digest(frames[run["run_id"] + ".csv"]),
            "capture_sha256": digest(frames[run["run_id"] + ".capture.json"]),
        }
        technical.append(
            {
                "run_id": run["run_id"],
                "native_evidence": record,
                "evidence_sha256": digest(
                    json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
                ),
            }
        )
    technical.sort(key=lambda r: r["run_id"])
    if prepared is not None:
        require(
            prepared["native_view_files_sha256"] == native_hashes
            and prepared["records"] == technical,
            "Prepared native evidence changed",
        )
    if approvals_raw is not None:
        approved = {r["run_id"]: r["evidence_sha256"] for r in csv_rows(approvals_raw)}
        require(
            approved == {r["run_id"]: r["evidence_sha256"] for r in technical},
            "Approved native evidence hashes mismatch",
        )
        native_files["approved_runs.csv"] = approvals_raw
    if prior_audit is not None:
        require(
            prior_audit["native_view_files_sha256"]
            == {name: digest(raw) for name, raw in native_files.items()},
            "Prior audit snapshot/approvals no longer matches inputs",
        )
    evidence.check()
    return evidence, protocol, rows, native_files, binding, lineage, technical, grants, prior_audit


def git_directory(path):
    return (path / ".git").exists()


def execute(output, *, mode, **kwargs):
    """One-shot; audit-only and score permissions are not interchangeable."""
    output = Path(output)
    no_symlinks(output)
    require(
        mode in {"prepare", "audit", "score"} and output.is_absolute() and ".." not in output.parts,
        "Invalid mode/output",
    )
    require(
        not output.exists()
        and output.parent.is_dir()
        and not any(git_directory(p) for p in (output.parent, *output.parents)),
        "Output must be new, outside Git",
    )
    # Protect source directory even when an operator selects a malicious output path.
    metadata = load_json(read(Path(kwargs["manifest_path"])))
    protected = [Path(r["source_directory"]).resolve() for r in metadata["runs"]]
    require(
        not any(
            output.resolve().is_relative_to(p) or p.is_relative_to(output.resolve())
            for p in protected
        ),
        "Output overlaps raw data",
    )
    output.mkdir(mode=0o700)
    receipt = {
        "schema_version": SCHEMA_VERSION,
        "status": "BLOCKED",
        "mode": mode,
        "started_at": datetime.now(UTC).isoformat(),
        "native_audit_calls": 0,
        "scorer_calls": 0,
        "production_approved": False,
        "thresholds_updated": False,
        "scoring_permission_implied_by_audit": False,
        "requested_pins": {k: v for k, v in kwargs.items() if k.endswith("_sha256")},
        "wrapper_sha256": digest(Path(__file__).read_bytes()),
    }
    results = []
    evidence = None
    exit_code = 2
    try:
        (
            evidence,
            protocol,
            rows,
            native_files,
            binding,
            lineage,
            technical,
            grants,
            prior_audit,
        ) = validate(mode=mode, **kwargs)
        receipt["binding"] = binding
        receipt["native_lineage"] = lineage

        def check():
            evidence.check()
            require(code_fingerprint() == protocol["code_fingerprint"], "Source drift")
            require(
                digest(Path(__file__).read_bytes()) == protocol["wrapper_sha256"], "Wrapper drift"
            )

        check()
        receipt["native_view_files_sha256"] = {n: digest(b) for n, b in native_files.items()}
        if mode == "prepare":
            # Pure canonical metadata/hash preparation: never audit, parse EAR or approve runs.
            write(
                output / "native-evidence.json",
                {
                    "schema_version": SCHEMA_VERSION,
                    "status": "EVIDENCE_PREPARED_NOT_APPROVED",
                    "preparation_authorization_sha256": kwargs["authorization"][
                        "EVIDENCE_PREPARATION_ONLY"
                    ]["sha256"],
                    "binding": binding,
                    "records": technical,
                    "native_view_files_sha256": receipt["native_view_files_sha256"],
                    "native_audit_calls": 0,
                    "scorer_calls": 0,
                },
            )
            check()
            receipt["status"] = "EVIDENCE_PREPARED_NOT_APPROVED"
            exit_code = 0
        elif mode == "audit":
            view = output / "native-snapshot"
            view.mkdir(mode=0o700)
            for name, raw in native_files.items():
                write(view / name, raw)
            view_hashes = {str(p): digest(read(p)) for p in view.iterdir()}
            check()
            receipt["native_audit_calls"] += 1
            audit = audit_dataset(
                view, approvals_path=view / "approved_runs.csv", include_samples=True
            )
            require(
                audit["analysis_ready"]
                and audit["counts"]["eligible"] == 10
                and {r["run_id"] for r in audit["runs"]} == {r["run_id"] for r in rows},
                "Native audit rejected frozen cohort",
            )
            require(
                {str(p): digest(read(p)) for p in view.iterdir()} == view_hashes,
                "Native snapshot drift",
            )
            check()
            receipt["native_audit_pass"] = True
            samples_path = output / "audit-samples.json"
            samples_document = {
                "schema_version": SCHEMA_VERSION,
                "binding": binding,
                "native_lineage": lineage,
                "records": [
                    {k: r[k] for k in ("run_id", "participant", "scenario", "samples")}
                    for r in audit["runs"]
                ],
            }
            write(samples_path, samples_document)
            receipt["audited_samples"] = {
                "path": str(samples_path),
                "sha256": digest(read(samples_path)),
            }
            receipt["status"] = "NATIVE_AUDIT_PASS_NOT_SCORED"
            check()
            exit_code = 0
        else:
            # Consume the previously approved audit snapshot; no re-audit may substitute for it.
            samples_doc = evidence.document(prior_audit["audited_samples"])
            require(
                samples_doc["schema_version"] == SCHEMA_VERSION
                and samples_doc["binding"] == binding
                and samples_doc["native_lineage"] == lineage
                and len(samples_doc["records"]) == 10
                and sorted(r["run_id"] for r in samples_doc["records"]) == binding["run_ids"],
                "Approved audit samples missing/tampered",
            )
            for r in samples_doc["records"]:
                source = next(row for row in rows if row["run_id"] == r["run_id"])
                require(
                    r["participant"] == source["participant"]
                    and r["scenario"] == source["scenario"],
                    "Audited sample metadata mismatch",
                )
            receipt["approved_audit_receipt_sha256"] = grants["SCORING_ONLY"]["audit_receipt"][
                "sha256"
            ]
            receipt["approved_audit_receipt_review_sha256"] = grants["SCORING_ONLY"][
                "audit_receipt_review"
            ]["sha256"]
            check()
            by_id = {r["run_id"]: r for r in samples_doc["records"]}
            results = [
                {
                    "slot": r["slot"],
                    "run_id": r["run_id"],
                    "participant": r["participant"],
                    "scenario": r["scenario"],
                    "status": "NOT_EXECUTED",
                }
                for r in sorted(rows, key=lambda r: r["slot"])
            ]
            config = LivenessConfig(**PARAMETERS)
            for row in results:
                check()
                try:
                    samples = by_id[row["run_id"]]["samples"]
                    receipt["scorer_calls"] += 1
                    outcome = evaluate_ear_series(
                        [s["n_faces"] for s in samples], [s["ear"] for s in samples], config
                    )
                    pair = (outcome.status.value, outcome.error_code.value)
                    valid = (
                        pair == ("pass", "none")
                        or pair == ("fail", "no_liveness_signal")
                        or pair[0] == "insufficient_data"
                        and pair[1] in {"no_face", "multiple_faces", "not_enough_frames"}
                    )
                    if not valid:
                        raise RuntimeError("Unsupported/model error outcome")
                    row.update(
                        status=outcome.status.value.upper(), error_code=outcome.error_code.value
                    )
                except Exception:
                    row.update(status="ERROR", error_code="SYSTEM_ERROR")
                    raise
            check()
            receipt["status"] = "SUCCESS"
            exit_code = 0
    except Exception as exc:  # noqa: BLE001 -- Record fatal failures; never retry or report success.
        receipt["status"] = (
            "FAILED" if receipt["native_audit_calls"] or receipt["scorer_calls"] else "BLOCKED"
        )
        receipt["error_type"] = type(exc).__name__
        receipt["blocked_gate"] = str(exc) if isinstance(exc, Blocked) else None
        # Never serialize exception text containing frame/identity content.
    receipt["finished_at"] = datetime.now(UTC).isoformat()
    receipt["exit_code"] = exit_code
    if evidence:
        receipt["evidence_sha256"] = {p: digest(b) for p, b in evidence.snapshot.items()}
    if results:
        complete = receipt["status"] == "SUCCESS"
        write(
            output / "results.json",
            {
                "parameters": PARAMETERS,
                "records": results,
                "overall": metrics(results, complete),
                "by_participant": {
                    p: metrics([r for r in results if r["participant"] == p], complete)
                    for p in ("P05", "P06")
                },
                "by_scenario": {
                    s: metrics([r for r in results if r["scenario"] == s], complete)
                    for s in ("spoof_print", "spoof_screen")
                },
            },
        )
    # Publish receipt last: an interrupted write must not leave a SUCCESS receipt
    # without the corresponding complete report/checksum artifacts.
    receipt_raw = (
        json.dumps(receipt, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    ).encode()
    sums = (
        "".join(
            digest(read(p)) + "  " + p.name + "\n" for p in sorted(output.iterdir()) if p.is_file()
        )
        + digest(receipt_raw)
        + "  execution-receipt.json\n"
    )
    write(output / "SHA256SUMS", sums.encode())
    write(output / "execution-receipt.json", receipt_raw)
    return receipt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["prepare", "audit", "score"], required=True)
    for name in ("protocol", "lock", "manifest"):
        parser.add_argument("--" + name, dest=name + "_path", type=Path, required=True)
        parser.add_argument("--" + name + "-sha256", required=True)
    for name in ("preparation-authorization", "audit-authorization", "scoring-authorization"):
        parser.add_argument("--" + name, type=Path)
        parser.add_argument("--" + name + "-sha256")
    parser.add_argument("--output", type=Path, required=True)
    args = vars(parser.parse_args(argv))
    authorization = {}
    for name, scope in [
        ("preparation_authorization", "EVIDENCE_PREPARATION_ONLY"),
        ("audit_authorization", "NATIVE_AUDIT_ONLY"),
        ("scoring_authorization", "SCORING_ONLY"),
    ]:
        authorization[scope] = {"path": str(args.pop(name)), "sha256": args.pop(name + "_sha256")}
    try:
        receipt = execute(authorization=authorization, **args)
    except (OSError, ValueError, KeyError, TypeError):
        print("BLOCKED: invalid inputs/output; no scoring permission inferred")
        return 2
    print(receipt["status"])
    return receipt["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
