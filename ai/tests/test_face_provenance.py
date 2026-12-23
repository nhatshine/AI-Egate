"""Provenance tổng hợp; không tải model hay suy luận ảnh thật."""

import copy
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

np = pytest.importorskip("numpy", reason="Test tổng hợp Face cần NumPy tùy chọn")
from kiosk_ai.face import provenance


@pytest.fixture
def contract(tmp_path_factory, monkeypatch):
    from ai.tests.provenance_fixtures import configure_trust
    return configure_trust(tmp_path_factory.mktemp("synthetic-trust"), monkeypatch)


def test_roundtrip_and_exclusive_writes(tmp_path, contract):
    path = tmp_path / "reference.npy"
    provenance.save_reference(path, np.ones(512, dtype=np.float32), contract)
    artifact = provenance.read_reference(path)
    assert provenance.validate_reference(artifact, contract).dtype == np.float32
    before = (path.read_bytes(), provenance.sidecar(path).read_bytes())
    with pytest.raises(FileExistsError):
        provenance.save_reference(path, np.ones(512, dtype=np.float32), contract)
    assert before == (path.read_bytes(), provenance.sidecar(path).read_bytes())


def test_schema2_exact_fields_and_canonical_json(tmp_path, contract):
    path = tmp_path / "reference.npy"
    provenance.save_reference(path, np.ones(512, np.float32), contract)
    raw = provenance.sidecar(path).read_bytes()
    record = json.loads(raw)
    assert record["schema_version"] == 2
    assert set(record) == {"schema_version", "contract_schema", "embedding_sha256",
                           "execution_contract", "execution_contract_sha256",
                           "supply_chain_receipt_sha256"}
    assert raw == json.dumps(record, sort_keys=True, separators=(",", ":"),
                             ensure_ascii=False, allow_nan=False).encode("utf-8")


@pytest.mark.parametrize("version", [1, 99])
def test_legacy_and_unknown_schema_rejected(tmp_path, contract, version):
    path = tmp_path / "reference.npy"
    provenance.save_reference(path, np.ones(512, np.float32), contract)
    raw = path.read_bytes()
    legacy = {"schema_version": version, "runtime": contract,
              "embedding_sha256": provenance.sha256(raw)}
    with pytest.raises(ValueError):
        provenance.validate_reference(
            provenance.ReferenceArtifact(raw, json.dumps(legacy).encode()), contract
        )


@pytest.mark.parametrize("field", ["execution_contract_sha256", "supply_chain_receipt_sha256",
                                  "contract_schema", "extra"])
def test_schema2_hashes_and_strict_keys(tmp_path, contract, field):
    path = tmp_path / "ref.npy"
    provenance.save_reference(path, np.ones(512, np.float32), contract)
    artifact = provenance.read_reference(path)
    record = json.loads(artifact.metadata)
    record[field] = "f" * 64
    with pytest.raises(ValueError):
        provenance.validate_reference(
            provenance.ReferenceArtifact(artifact.embedding, json.dumps(record).encode()), contract
        )


def test_receipt_pin_is_checked_against_configured_source(tmp_path, contract, monkeypatch):
    path = tmp_path / "ref.npy"
    provenance.save_reference(path, np.ones(512, np.float32), contract)
    artifact = provenance.read_reference(path)
    fake = copy.deepcopy(contract)
    fake["supply_chain_receipt_sha256"] = "f" * 64
    record = json.loads(artifact.metadata)
    record["supply_chain_receipt_sha256"] = "f" * 64
    monkeypatch.setenv("EGATE_RUNTIME_RECEIPT_SHA256", "f" * 64)
    with pytest.raises(ValueError):
        provenance.validate_reference(
            provenance.ReferenceArtifact(artifact.embedding, json.dumps(record).encode()), fake
        )


@pytest.mark.parametrize("array", [np.ones(512, np.float64), np.ones(511, np.float32),
                                   np.zeros(512, np.float32), np.full(512, np.nan, np.float32)])
def test_schema2_valid_checksum_cannot_hide_invalid_npy(tmp_path, contract, array):
    import io
    path = tmp_path / "ref.npy"
    provenance.save_reference(path, np.ones(512, np.float32), contract)
    record = json.loads(provenance.sidecar(path).read_bytes())
    buffer = io.BytesIO()
    np.save(buffer, array, allow_pickle=False)
    raw = buffer.getvalue()
    record["embedding_sha256"] = provenance.sha256(raw)
    with pytest.raises(ValueError):
        provenance.validate_reference(provenance.ReferenceArtifact(raw, json.dumps(record).encode()),
                                      contract)


@pytest.mark.parametrize("field", ["preprocessing", "representation"])
def test_writer_rejects_arbitrary_person_fields_before_creating_files(tmp_path, contract, field):
    value = copy.deepcopy(contract)
    value["execution_contract"][field]["subject_name"] = "SYNTHETIC PERSON"
    path = tmp_path / "ref.npy"
    with pytest.raises(ValueError):
        provenance.save_reference(path, np.ones(512, np.float32), value)
    assert not path.exists() and not provenance.sidecar(path).exists()


def _repin_synthetic_identity(contract, identity, monkeypatch):
    import os

    expected = copy.deepcopy(contract)
    expected["execution_contract"]["runtime_identity"] = identity
    path = Path(os.environ["EGATE_RUNTIME_RECEIPT"])
    receipt = json.loads(path.read_text(encoding="utf-8"))
    receipt["runtime_identity"] = identity
    path.write_text(json.dumps(receipt), encoding="utf-8")
    digest = provenance.sha256(path.read_bytes())
    monkeypatch.setenv("EGATE_RUNTIME_RECEIPT_SHA256", digest)
    expected["supply_chain_receipt_sha256"] = digest
    return expected


@pytest.mark.parametrize("container", [(), ("python",), ("platform",), ("cv2",),
                                       ("distributions",),
                                       ("distributions", "deepface")])
def test_nested_person_fields_rejected_even_with_matching_pinned_receipt(
    tmp_path, contract, monkeypatch, container
):
    from kiosk_ai.face.runtime_identity import approved_receipt

    path = tmp_path / "existing-valid.npy"
    provenance.save_reference(path, np.ones(512, np.float32), contract)
    valid = provenance.read_reference(path)
    identity = copy.deepcopy(contract["execution_contract"]["runtime_identity"])
    target = identity
    for key in container:
        target = target[key]
    target["subject_name"] = (
        {**identity["distributions"]["deepface"], "version": "SYNTHETIC PERSON"}
        if container == ("distributions",) else "SYNTHETIC PERSON"
    )
    expected = _repin_synthetic_identity(contract, identity, monkeypatch)
    if container == ("distributions",):
        expected["execution_contract"]["versions"]["subject_name"] = "SYNTHETIC PERSON"
    record = json.loads(valid.metadata)
    record["execution_contract"] = expected["execution_contract"]
    record["execution_contract_sha256"] = provenance.sha256(
        provenance.canonical(expected["execution_contract"])
    )
    record["supply_chain_receipt_sha256"] = expected["supply_chain_receipt_sha256"]
    invalid = provenance.ReferenceArtifact(valid.embedding, provenance.canonical(record))
    with pytest.raises(ValueError):
        approved_receipt()
    with pytest.raises(ValueError):
        provenance.validate_reference(invalid, expected)
    output = tmp_path / "must-not-be-written.npy"
    with pytest.raises(ValueError):
        provenance.save_reference(output, np.ones(512, np.float32), expected)
    assert not output.exists() and not provenance.sidecar(output).exists()
    assert provenance.read_reference(path) == valid


@pytest.mark.parametrize("path,value", [
    (("python",), []), (("python", "version"), None),
    (("python", "implementation"), 1), (("python", "abi"), False),
    (("platform",), "not-an-object"), (("platform", "os"), {}),
    (("platform", "release"), None), (("platform", "architecture"), ""),
    (("distributions",), []), (("distributions", "deepface"), []),
    (("distributions", "deepface", "version"), True),
    (("distributions", "deepface", "metadata_sha256"), "invalid"),
    (("distributions", "retina-face", "wheel_metadata_sha256"), 42),
    (("distributions", "mediapipe", "record_sha256"), None),
    (("cv2",), []), (("cv2", "active_version"), None),
    (("cv2", "native_sha256"), False),
    (("cv2", "build_information_sha256"), "invalid"),
    (("cv2", "record_owner"), "other-distribution"),
])
def test_approved_runtime_identity_rejects_wrong_nested_types(contract, monkeypatch, path, value):
    from kiosk_ai.face.runtime_identity import approved_receipt

    identity = copy.deepcopy(contract["execution_contract"]["runtime_identity"])
    target = identity
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    _repin_synthetic_identity(contract, identity, monkeypatch)
    with pytest.raises(ValueError):
        approved_receipt()


@pytest.mark.parametrize("path", [("python",), ("platform", "architecture"),
                                  ("distributions", "deepface"),
                                  ("distributions", "retina-face", "record_sha256"),
                                  ("cv2", "active_version")])
def test_approved_runtime_identity_requires_exact_nested_keys(contract, monkeypatch, path):
    from kiosk_ai.face.runtime_identity import approved_receipt

    identity = copy.deepcopy(contract["execution_contract"]["runtime_identity"])
    target = identity
    for key in path[:-1]:
        target = target[key]
    del target[path[-1]]
    _repin_synthetic_identity(contract, identity, monkeypatch)
    with pytest.raises(ValueError):
        approved_receipt()


@pytest.mark.parametrize(
    "bad",
    [np.ones(511), np.zeros(512), np.full(512, np.nan), np.full(512, np.inf), np.ones((1, 512))],
)
def test_invalid_vectors_never_written(tmp_path, contract, bad):
    path = tmp_path / "reference.npy"
    with pytest.raises(ValueError):
        provenance.save_reference(path, bad, contract)
    assert not path.exists()


@pytest.mark.parametrize("change", ["hash", "runtime", "json", "missing"])
def test_tampering_rejected(tmp_path, contract, change):
    path = tmp_path / "reference.npy"
    provenance.save_reference(path, np.ones(512, dtype=np.float32), contract)
    meta = provenance.sidecar(path)
    record = json.loads(meta.read_text())
    if change == "hash":
        record["embedding_sha256"] = "b" * 64
    elif change == "runtime":
        record["execution_contract"]["pipeline_version"] = "other"
    elif change == "json":
        meta.write_text("{")
    else:
        meta.unlink()
    if change in ("hash", "runtime"):
        meta.write_text(json.dumps(record))
    with pytest.raises((ValueError, OSError)):
        provenance.validate_reference(provenance.read_reference(path), contract)


def test_bare_vector_cannot_bypass_provenance(contract):
    with pytest.raises(TypeError):
        provenance.validate_reference(np.ones(512, dtype=np.float32), contract)


def test_verification_revalidates_artifact_before_model_or_match(tmp_path, contract, monkeypatch):
    from kiosk_ai import pipeline

    monkeypatch.setattr(pipeline, "runtime_contract", lambda: contract)
    calls = []
    monkeypatch.setattr(pipeline, "extract_face_embedding", lambda image: calls.append("model"))
    monkeypatch.setattr(pipeline, "verify_match", lambda a, b: calls.append("match"))
    image = np.zeros((8, 8, 3), dtype=np.uint8)
    path = tmp_path / "ref.npy"
    provenance.save_reference(path, np.ones(512, dtype=np.float32), contract)
    artifact = provenance.read_reference(path)
    invalid = [
        np.ones(512, dtype=np.float32),
        provenance.ReferenceArtifact(artifact.embedding, b"{}"),
        provenance.ReferenceArtifact(b"changed", artifact.metadata),
        provenance.ReferenceArtifact(artifact.embedding, json.dumps({
            "schema_version": 1, "runtime": contract,
            "embedding_sha256": provenance.sha256(artifact.embedding),
        }).encode()),
    ]
    for reference in invalid:
        assert pipeline.verify_face_pipeline(image, reference)["status"] == "error"
    assert calls == []
    monkeypatch.setattr(pipeline, "extract_face_embedding", lambda image: np.ones(512, np.float32))
    monkeypatch.setattr(pipeline, "verify_match", lambda a, b: {"status": "ok", "similarity": 1.0})
    assert pipeline.verify_face_pipeline(image, artifact)["status"] == "ok"


def test_shared_extraction_applies_clahe_once(contract, monkeypatch):
    from kiosk_ai.face import shared

    calls = []
    image = np.zeros((8, 8, 3), dtype=np.uint8)
    enhanced = image + 1
    monkeypatch.setattr(shared, "runtime_contract", lambda: contract)
    monkeypatch.setattr(shared, "enhance_face_image", lambda value: calls.append(value) or enhanced)

    def model(value):
        assert value is enhanced
        return np.ones(512, np.float32)

    monkeypatch.setattr(shared, "get_face_embedding", model)
    assert shared.extract_face_embedding(image).shape == (512,)
    assert len(calls) == 1 and calls[0] is image


@pytest.mark.parametrize("count,code", [(0, "FACE_NOT_DETECTED"), (2, "MULTIPLE_FACES")])
def test_embedder_requires_exactly_one_face(monkeypatch, count, code):
    from kiosk_ai.face import embedder

    monkeypatch.setattr(embedder, "warmup_face_model", lambda: None)

    def represent(**kwargs):
        assert kwargs["detector_backend"] == "opencv"
        assert kwargs["align"] is True and kwargs["normalization"] == "base"
        return [{"embedding": np.ones(512)} for _ in range(count)]

    monkeypatch.setitem(
        sys.modules, "deepface", SimpleNamespace(DeepFace=SimpleNamespace(represent=represent))
    )
    with pytest.raises(LookupError, match=code):
        embedder.get_face_embedding(np.zeros((8, 8, 3), dtype=np.uint8))


def test_partial_write_fails_closed_without_overwriting(tmp_path, contract, monkeypatch):
    path = tmp_path / "ref.npy"
    original = provenance.os.open

    def fail_metadata(name, *args, **kwargs):
        if str(name).endswith(".meta.json"):
            raise OSError("synthetic write error")
        return original(name, *args, **kwargs)

    monkeypatch.setattr(provenance.os, "open", fail_metadata)
    with pytest.raises(OSError):
        provenance.save_reference(path, np.ones(512, np.float32), contract)
    before = path.read_bytes()
    with pytest.raises(OSError):
        provenance.read_reference(path)
    with pytest.raises(FileExistsError):
        provenance.save_reference(path, np.ones(512, np.float32), contract)
    assert path.read_bytes() == before


def test_duplicate_metadata_keys_rejected(tmp_path, contract):
    path = tmp_path / "ref.npy"
    provenance.save_reference(path, np.ones(512, np.float32), contract)
    artifact = provenance.read_reference(path)
    with pytest.raises(ValueError, match="khóa trùng"):
        provenance.validate_reference(
            provenance.ReferenceArtifact(
                artifact.embedding, b'{"schema_version": 1, "schema_version": 1}'
            ),
            contract,
        )


def _load_script(relative):
    spec = importlib.util.spec_from_file_location(
        "enrollment_under_test", Path(__file__).resolve().parents[2] / relative
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_legacy_script_never_creates_output(tmp_path):
    module = _load_script("scripts/db/generate_embeddings.py")
    with pytest.raises(RuntimeError, match="bị chặn"):
        module.image_to_embedding("unused", str(tmp_path / "ref.npy"))
    assert list(tmp_path.iterdir()) == []


def test_enrollment_uses_shared_pipeline_without_copying_image(tmp_path, contract, monkeypatch):
    import cv2
    from kiosk_ai.face import shared

    module = _load_script("scripts/ai/build_reference_embeddings.py")
    monkeypatch.setattr(provenance, "runtime_contract", lambda: copy.deepcopy(contract))
    image = np.zeros((8, 8, 3), np.uint8)
    calls = []
    monkeypatch.setattr(cv2, "imread", lambda *args: image)
    monkeypatch.setattr(
        shared,
        "extract_face_embedding",
        lambda value: calls.append(value) or np.ones(512, np.float32),
    )
    output = tmp_path / "ref.npy"
    module.enroll(tmp_path / "not-read.jpg", output, tmp_path / "model")
    assert len(calls) == 1 and calls[0] is image
    assert sorted(p.name for p in tmp_path.iterdir()) == ["ref.npy", "ref.npy.meta.json"]
    assert provenance.validate_reference(provenance.read_reference(output), contract).shape == (
        512,
    )


def test_existing_metadata_alone_blocks_write(tmp_path, contract):
    path = tmp_path / "ref.npy"
    provenance.sidecar(path).write_bytes(b"existing")
    with pytest.raises(FileExistsError):
        provenance.save_reference(path, np.ones(512, np.float32), contract)
    assert not path.exists()
    assert provenance.sidecar(path).read_bytes() == b"existing"


def test_missing_offline_models_fail_without_importing_deepface(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPFACE_HOME", str(tmp_path))
    monkeypatch.setenv("DEEPFACE_BACKEND_ENGINE", "tensorflow")
    monkeypatch.setitem(sys.modules, "deepface", None)
    with pytest.raises(ValueError, match="approved"):
        provenance.runtime_contract()


def test_reference_read_error_is_not_accepted(tmp_path):
    with pytest.raises(OSError):
        provenance.read_reference(tmp_path / "missing.npy")


@pytest.mark.parametrize("field", ["align", "normalization", "detector_backend", "model_name"])
def test_real_configuration_keys_are_bound(tmp_path, monkeypatch, field, contract):
    expected = copy.deepcopy(contract)
    path = tmp_path / "ref.npy"
    provenance.save_reference(path, np.ones(512, np.float32), expected)
    record = json.loads(provenance.sidecar(path).read_text())
    record["execution_contract"]["representation"][field] = "wrong"
    artifact = provenance.ReferenceArtifact(path.read_bytes(), json.dumps(record).encode())
    with pytest.raises(ValueError):
        provenance.validate_reference(artifact, expected)


def test_verification_detects_runtime_change_before_matching(tmp_path, contract, monkeypatch):
    from kiosk_ai import pipeline

    path = tmp_path / "ref.npy"
    provenance.save_reference(path, np.ones(512, np.float32), contract)
    monkeypatch.setattr(pipeline, "runtime_contract", lambda: copy.deepcopy(contract))

    def changed(image):
        contract["execution_contract"]["weights"] = {"arcface": "changed"}
        return np.ones(512, np.float32)

    monkeypatch.setattr(pipeline, "extract_face_embedding", changed)
    monkeypatch.setattr(pipeline, "verify_match", lambda *args: pytest.fail("must not match"))
    assert (
        pipeline.verify_face_pipeline(
            np.zeros((8, 8, 3), np.uint8), provenance.read_reference(path)
        )["status"]
        == "error"
    )


def test_runtime_fingerprint_binds_weight_bytes_and_effective_keras(
    tmp_path_factory, monkeypatch
):
    from ai.tests.provenance_fixtures import configure_trust
    root = tmp_path_factory.mktemp("fingerprint-models")
    before = configure_trust(root, monkeypatch)
    monkeypatch.setenv("TF_USE_LEGACY_KERAS", "1")
    assert provenance.runtime_contract() == before
    expected_hash = provenance.sha256(b"synthetic-not-model:arcface_weights.h5")
    assert before["execution_contract"]["weights"]["arcface_weights.h5"] == expected_hash
    (root / ".deepface/weights/arcface_weights.h5").write_bytes(b"changed-synthetic")
    with pytest.raises(ValueError, match="approved"):
        provenance.runtime_contract()


@pytest.mark.parametrize("value", [np.zeros(512), np.ones(511), np.full(512, np.nan)])
def test_mock_model_invalid_vector_is_rejected(monkeypatch, value):
    from kiosk_ai.face import embedder

    monkeypatch.setattr(embedder, "warmup_face_model", lambda: None)
    fake = SimpleNamespace(represent=lambda **kwargs: [{"embedding": value}])
    monkeypatch.setitem(sys.modules, "deepface", SimpleNamespace(DeepFace=fake))
    with pytest.raises(RuntimeError, match="MODEL_ERROR"):
        embedder.get_face_embedding(np.zeros((8, 8, 3), np.uint8))


def test_first_write_error_creates_nothing(tmp_path, contract, monkeypatch):
    def denied(*args, **kwargs):
        raise PermissionError("synthetic")

    monkeypatch.setattr(provenance.os, "open", denied)
    with pytest.raises(PermissionError):
        provenance.save_reference(tmp_path / "ref.npy", np.ones(512, np.float32), contract)
    assert list(tmp_path.iterdir()) == []


def test_enrollment_decode_error_creates_nothing(tmp_path, contract, monkeypatch):
    import cv2

    # Import the consumer before patching its provider, including when run alone.
    importlib.import_module("kiosk_ai.face.shared")
    module = _load_script("scripts/ai/build_reference_embeddings.py")
    monkeypatch.setattr(provenance, "runtime_contract", lambda: copy.deepcopy(contract))
    monkeypatch.setattr(cv2, "imread", lambda *args: None)
    with pytest.raises(ValueError, match="decode"):
        module.enroll(tmp_path / "unused.jpg", tmp_path / "ref.npy", tmp_path / "model")
    assert list(tmp_path.iterdir()) == []
