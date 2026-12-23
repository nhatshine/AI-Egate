"""Đi hết enrollment/loader/verification; chỉ mock biên model, decode và OS.

Bytes weights/ảnh là dữ liệu tổng hợp không thể dùng để inference thật.
Receipt giả chỉ tồn tại trong tmp_path của test, không phải phê duyệt dữ liệu.
"""

import copy
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

np = pytest.importorskip("numpy")
cv2 = pytest.importorskip("cv2")
pytest.importorskip("scipy")
pytest.importorskip("fastapi")


@pytest.fixture
def smoke_env(tmp_path, monkeypatch):
    repo = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location(
        "offline_smoke_cli", repo / "scripts/ai/smoke_face_offline.py"
    )
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    from app.services import embedding_store
    from kiosk_ai.face import embedder, provenance

    from ai.experiments import face_verification as benchmark

    monkeypatch.setattr(embedder, "_MODEL_INITIALIZED", False)
    monkeypatch.setattr(embedder, "_MODEL_CONTRACT", None)
    package = tmp_path / "package"
    for module in (
        "DeepFace.py",
        "modules/representation.py",
        "modules/detection.py",
        "modules/preprocessing.py",
        "modules/modeling.py",
        "commons/backend_utils.py",
        "models/facial_recognition/tf/ArcFace.py",
        "models/face_detection/opencv/OpenCv.py",
    ):
        path = package / "deepface" / module
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# synthetic; not executable model code")
    monkeypatch.setattr(
        provenance.importlib.metadata,
        "distribution",
        lambda name: SimpleNamespace(locate_file=lambda sub: package / sub),
    )
    monkeypatch.setattr(
        provenance.importlib.metadata,
        "version",
        lambda name: "0.0.104" if name == "deepface" else "synthetic",
    )
    model_home = tmp_path / "models"
    weights = model_home / ".deepface/weights"
    weights.mkdir(parents=True)
    arcface = weights / "arcface_weights.h5"
    arcface.write_bytes(b"NOT-ARCFACE-SYNTHETIC-TEST-ONLY")
    for name in ("haarcascade_eye.xml", "haarcascade_frontalface_default.xml"):
        target = package / "cv2/data" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"NOT-A-CLASSIFIER")
    monkeypatch.setenv("DEEPFACE_HOME", str(model_home))
    monkeypatch.setenv("DEEPFACE_BACKEND_ENGINE", "tensorflow")
    from ai.tests.provenance_fixtures import configure_trust
    configure_trust(model_home, monkeypatch, cv_root=package)
    monkeypatch.setattr(cli, "ARCFACE_SHA256", benchmark.file_sha(arcface))
    state = SimpleNamespace(case=None, model_error=False, change_weights=False, calls=[])

    class FaceNotDetected(ValueError):
        pass

    def represent(**kwargs):
        state.calls.append(state.case)
        assert kwargs["model_name"] == "ArcFace"
        assert kwargs["detector_backend"] == "opencv"
        assert kwargs["align"] is True and kwargs["normalization"] == "base"
        assert kwargs["img_path"].dtype == np.uint8
        if state.change_weights:
            arcface.write_bytes(b"CHANGED-SYNTHETIC-WEIGHTS")
        if state.model_error:
            raise ValueError("synthetic model failure")
        if state.case == "no_face":
            raise FaceNotDetected("synthetic missing face")
        row = {"embedding": np.arange(1, 513, dtype=np.float32)}
        return [row, row] if state.case == "multiple_faces" else [row]

    fake_model = SimpleNamespace(
        backend_engine="tensorflow", build_model=lambda name: None, represent=represent
    )
    monkeypatch.setitem(sys.modules, "deepface", SimpleNamespace(DeepFace=fake_model))
    monkeypatch.setitem(
        sys.modules, "deepface.modules.exceptions", SimpleNamespace(FaceNotDetected=FaceNotDetected)
    )

    def decode(path, flags):
        state.case = Path(path).stem
        return np.full((32, 32, 3), 100, np.uint8)

    monkeypatch.setattr(cv2, "imread", decode)
    monkeypatch.setattr(cv2, "imdecode", lambda data, flags: decode(data.tobytes().decode(), flags))
    monkeypatch.setattr(cli.socket, "if_nameindex", lambda: [(1, "lo")])
    images = {}
    confirmation = {
        "approved": True,
        "reviewer": "SYNTHETIC_TEST_REVIEWER",
        "reviewed_at": "test-only",
        "evidence": "SYNTHETIC_NOT_A_PERMISSION",
    }
    for case in cli.CASES:
        image = tmp_path / f"{case}.jpg"
        image.write_bytes(case.encode())  # not image bytes; decode boundary is mocked
        images[case] = {**confirmation, "path": str(image), "purpose": "smoke_only"}
    snapshot = benchmark.runtime_record(model_home)
    record = {
        "schema_version": 1,
        "model_rights": {
            **confirmation,
            "scopes": sorted(cli.SCOPES),
            "artifact_sha256": cli.ARCFACE_SHA256,
        },
        "images": images,
        "runtime": snapshot,
        "artifacts": {
            name: {
                "sha256": sha,
                "source_url": "synthetic://fixture",
                "revision": "synthetic",
                "license_evidence": "TEST_ONLY",
            }
            for name, sha in snapshot["weights"].items()
        },
    }
    receipt = tmp_path / "receipt.json"
    receipt.write_text(json.dumps(record))
    return SimpleNamespace(
        cli=cli,
        receipt=receipt,
        home=model_home,
        record=record,
        output=tmp_path / "run",
        state=state,
        weight=arcface,
        model=fake_model,
        store=embedding_store,
    )


def test_full_production_flow_without_real_inference(smoke_env):
    env = smoke_env
    result = env.cli.smoke(env.receipt, env.home, env.output)
    assert result["threshold"] is None
    assert result["repeat_max_absolute_delta"] == 0
    assert result["probe_cosine"] == pytest.approx(1)
    assert result["negative_errors"] == {
        "no_face": "FACE_NOT_DETECTED",
        "multiple_faces": "MULTIPLE_FACES",
    }
    assert (env.output / "reference.npy.meta.json").is_file()
    published = json.loads((env.output / "smoke_report.json").read_text())
    assert published == result
    assert "SYNTHETIC_TEST_REVIEWER" not in json.dumps(result)
    assert str(env.receipt.parent) not in json.dumps(result)
    assert len(env.state.calls) == 5  # invalid provenance never invokes model


@pytest.mark.parametrize("problem", ["approval", "scope", "hash", "runtime", "cascade", "image"])
def test_preflight_rejects_without_inference_or_output(smoke_env, problem):
    env = smoke_env
    record = copy.deepcopy(env.record)
    if problem == "approval":
        record["model_rights"]["approved"] = False
    elif problem == "scope":
        record["model_rights"]["scopes"] = ["research"]
    elif problem == "hash":
        record["model_rights"]["artifact_sha256"] = "0" * 64
    elif problem == "runtime":
        record["runtime"]["backend_engine"] = "other"
    elif problem == "cascade":
        record["artifacts"]["haarcascade_eye.xml"]["sha256"] = "0" * 64
    else:
        record["images"]["probe"]["approved"] = False
    env.receipt.write_text(json.dumps(record))
    with pytest.raises(ValueError):
        env.cli.smoke(env.receipt, env.home, env.output)
    assert env.state.calls == [] and not env.output.exists()


def test_missing_weights_and_changed_binary_are_blocked(smoke_env):
    env = smoke_env
    env.weight.write_bytes(b"ANOTHER-ARTIFACT")
    with pytest.raises(ValueError):
        env.cli.preflight(env.receipt, env.home)
    env.weight.unlink()  # synthetic test-only fixture, never real artifact
    with pytest.raises(ValueError):
        env.cli.preflight(env.receipt, env.home)
    assert env.state.calls == []


def test_requires_os_network_isolation(smoke_env, monkeypatch):
    env = smoke_env
    monkeypatch.setattr(env.cli.socket, "if_nameindex", lambda: [(1, "lo"), (2, "eth0")])
    with pytest.raises(RuntimeError, match="namespace"):
        env.cli.smoke(env.receipt, env.home, env.output)
    assert not env.output.exists()


def test_no_overwrite(smoke_env):
    env = smoke_env
    env.cli.smoke(env.receipt, env.home, env.output)
    before = {p.name: p.read_bytes() for p in env.output.iterdir() if p.is_file()}
    with pytest.raises(FileExistsError):
        env.cli.smoke(env.receipt, env.home, env.output)
    assert all((env.output / name).read_bytes() == raw for name, raw in before.items())


@pytest.mark.parametrize("failure", ["warmup", "representation", "runtime_change", "decode"])
def test_model_or_runtime_failures_never_publish_success(smoke_env, monkeypatch, failure):
    env = smoke_env
    if failure == "warmup":

        def bad_model(name):
            raise ValueError("synthetic warmup failure")

        monkeypatch.setattr(env.model, "build_model", bad_model)
    elif failure == "representation":
        env.state.model_error = True
    elif failure == "runtime_change":
        env.state.change_weights = True
    else:
        monkeypatch.setattr(cv2, "imread", lambda *args: None)
    with pytest.raises((ValueError, RuntimeError)):
        env.cli.smoke(env.receipt, env.home, env.output)
    assert not (env.output / "smoke_report.json").exists()


def test_preflight_does_not_initialize_model(smoke_env):
    env = smoke_env
    assert (
        env.cli.main(
            ["--receipt", str(env.receipt), "--model-home", str(env.home), "--preflight-only"]
        )
        == 0
    )
    assert env.state.calls == [] and not env.output.exists()


def test_forbids_artifacts_inside_repo(smoke_env):
    with pytest.raises(ValueError):
        smoke_env.cli.external(smoke_env.cli.REPO / "data/private/smoke")


def test_change_before_report_publication_is_not_published(smoke_env, monkeypatch):
    from ai.experiments import face_verification as benchmark

    env = smoke_env
    write = benchmark.write_new

    def change_after_serialization(path, report):
        write(path, report)
        env.weight.write_bytes(b"CHANGED-BEFORE-PUBLICATION")

    monkeypatch.setattr(benchmark, "write_new", change_after_serialization)
    with pytest.raises(RuntimeError, match="MODEL_ERROR"):
        env.cli.smoke(env.receipt, env.home, env.output)
    assert not (env.output / "smoke_report.json").exists()
    assert (env.output / "reference.npy").is_file()  # no automatic cleanup


def test_incomplete_enrollment_never_reaches_backend_or_report(smoke_env, monkeypatch):
    from kiosk_ai.face import provenance

    env = smoke_env
    original = provenance.os.open

    def fail_sidecar(path, *args, **kwargs):
        if str(path).endswith(".meta.json"):
            raise OSError("SYNTHETIC IO FAILURE")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(provenance.os, "open", fail_sidecar)
    with pytest.raises(OSError):
        env.cli.smoke(env.receipt, env.home, env.output)
    assert (env.output / "reference.npy").is_file()
    assert not (env.output / "smoke_report.json").exists()
    with pytest.raises(Exception) as err:
        env.store.load_embedding("reference.npy", data_dir=env.output)
    assert err.value.status_code == 500


def test_relative_image_receipt_is_rejected(smoke_env):
    env = smoke_env
    record = copy.deepcopy(env.record)
    record["images"]["reference"]["path"] = "reference.jpg"
    env.receipt.write_text(json.dumps(record))
    with pytest.raises(ValueError, match="tuyệt đối"):
        env.cli.preflight(env.receipt, env.home)


def test_missing_probe_does_not_log_source_path(smoke_env, monkeypatch, capfd):
    env = smoke_env
    path = Path(env.record["images"]["probe"]["path"])
    monkeypatch.setattr(env.model, "build_model", lambda name: path.unlink())
    assert (
        env.cli.main(
            [
                "--receipt",
                str(env.receipt),
                "--model-home",
                str(env.home),
                "--output",
                str(env.output),
            ]
        )
        == 1
    )
    assert str(path) not in capfd.readouterr().err
    assert not (env.output / "smoke_report.json").exists()
