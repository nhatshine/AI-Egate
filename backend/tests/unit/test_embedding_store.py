import pytest
from app.core.errors import AppError
from app.services.embedding_store import load_embedding


@pytest.fixture
def dirs(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (tmp_path / "secret.npy").write_bytes(b"x")  # nằm NGOÀI data/
    (data / "a.txt").write_text("x")
    return tmp_path, data


def _assert_500(ref, data) -> None:
    with pytest.raises(AppError) as exc:
        load_embedding(ref, data_dir=data)
    assert exc.value.status_code == 500
    assert str(data) not in exc.value.message  # không lộ đường dẫn


def test_none_ref_is_500(dirs) -> None:
    _assert_500(None, dirs[1])


def test_path_traversal_is_blocked(dirs) -> None:
    _assert_500("../secret.npy", dirs[1])


def test_absolute_path_outside_data_is_blocked(dirs) -> None:
    _assert_500(str(dirs[0] / "secret.npy"), dirs[1])


def test_missing_file_is_500(dirs) -> None:
    _assert_500("khong-co.npy", dirs[1])


def test_non_npy_extension_is_500(dirs) -> None:
    _assert_500("a.txt", dirs[1])


def test_rejects_npy_without_metadata(dirs) -> None:
    np = pytest.importorskip("numpy")  # .venv 3.11 không có numpy: test này bị skip
    pytest.importorskip("kiosk_ai", reason="Cần PYTHONPATH=ai")
    np.save(dirs[1] / "v.npy", np.arange(512, dtype=np.float32))
    _assert_500("v.npy", dirs[1])


@pytest.fixture
def reference(dirs, monkeypatch, tmp_path_factory):
    import copy

    np = pytest.importorskip("numpy")
    pytest.importorskip("kiosk_ai", reason="Cần PYTHONPATH=ai")
    from kiosk_ai.face import provenance

    from ai.tests.provenance_fixtures import configure_trust
    contract = configure_trust(tmp_path_factory.mktemp("backend-trust"), monkeypatch)
    monkeypatch.setattr(provenance, "runtime_contract", lambda: copy.deepcopy(contract))
    path = dirs[1] / "v.npy"
    provenance.save_reference(path, np.ones(512, dtype=np.float32), contract)
    return path, contract


def test_loads_compatible_artifact(reference, dirs):
    from kiosk_ai.face.provenance import ReferenceArtifact, validate_reference

    artifact = load_embedding("v.npy", data_dir=dirs[1])
    assert isinstance(artifact, ReferenceArtifact)
    assert validate_reference(artifact, reference[1]).shape == (512,)


@pytest.mark.parametrize("field", ["pipeline_version", "representation", "weights", "engine"])
def test_rejects_incompatible_metadata(reference, dirs, field):
    import json

    from kiosk_ai.face.provenance import sidecar

    meta = sidecar(reference[0])
    value = json.loads(meta.read_text())
    value["execution_contract"][field] = "incompatible"
    meta.write_text(json.dumps(value))
    _assert_500("v.npy", dirs[1])


@pytest.mark.parametrize("content", ["{", "null", "[]", "{}", '{"schema_version": 1}'])
def test_rejects_malformed_metadata(reference, dirs, content):
    from kiosk_ai.face.provenance import sidecar

    sidecar(reference[0]).write_text(content)
    _assert_500("v.npy", dirs[1])


def test_rejects_embedding_hash_mismatch(reference, dirs):
    reference[0].write_bytes(b"changed")
    _assert_500("v.npy", dirs[1])


def test_empty_embedding_with_updated_hash_is_rejected(reference, dirs):
    import json

    from kiosk_ai.face.provenance import sha256, sidecar

    reference[0].write_bytes(b"")
    meta = sidecar(reference[0])
    value = json.loads(meta.read_text())
    value["embedding_sha256"] = sha256(b"")
    meta.write_text(json.dumps(value))
    _assert_500("v.npy", dirs[1])


@pytest.mark.parametrize("case", ["shape", "zero", "nan", "inf", "float64"])
def test_rejects_invalid_vector_even_with_matching_hash(reference, dirs, case):
    import json

    import numpy as np
    from kiosk_ai.face.provenance import sha256, sidecar

    values = {
        "shape": np.ones(511, dtype=np.float32),
        "zero": np.zeros(512, dtype=np.float32),
        "nan": np.full(512, np.nan, dtype=np.float32),
        "inf": np.full(512, np.inf, dtype=np.float32),
        "float64": np.ones(512),
    }
    np.save(reference[0], values[case], allow_pickle=False)
    meta = sidecar(reference[0])
    value = json.loads(meta.read_text())
    value["embedding_sha256"] = sha256(reference[0].read_bytes())
    meta.write_text(json.dumps(value))
    _assert_500("v.npy", dirs[1])


def test_sidecar_symlink_outside_data_rejected(reference, dirs):
    from kiosk_ai.face.provenance import sidecar

    meta = sidecar(reference[0])
    outside = dirs[0] / "outside.json"
    outside.write_bytes(meta.read_bytes())
    meta.unlink()
    try:
        meta.symlink_to(outside)
    except OSError as exc:
        if getattr(exc, "winerror", None) == 1314:
            pytest.skip("Windows không cấp quyền tạo symlink (WinError 1314)")
        raise
    _assert_500("v.npy", dirs[1])
