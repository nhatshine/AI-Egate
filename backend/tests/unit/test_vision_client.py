import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from app.core.config import Settings
from app.core.enums import ErrorCode
from app.core.errors import AppError
from app.services import vision_client
from app.services.vision_client import (
    RealVisionClient,
    StubVisionClient,
    _import_pipeline,
    get_vision_client,
)


def _ok(live: object, ref: object) -> dict:
    return {"status": "ok", "similarity": 0.8}


def _err(code: str):
    return lambda live, ref: {"status": "error", "error_code": code, "message": "x"}


def _qr_fail(image: object) -> str:
    raise LookupError("QR_UNREADABLE")


def _real(tmp_path, threshold=0.4, face=_ok, qr=lambda image: "CCCD|x") -> RealVisionClient:
    path = tmp_path / "thresholds.json"
    path.write_text(json.dumps({"face_verification": {"threshold": threshold}}), encoding="utf-8")
    ai = SimpleNamespace(decode_qr_text=qr, verify_face_pipeline=face)
    return RealVisionClient(thresholds_path=path, ai_loader=lambda: ai)


def _code(exc: pytest.ExceptionInfo[AppError]) -> tuple[ErrorCode, int]:
    return exc.value.code, exc.value.status_code


def test_decode_qr_text_ok(tmp_path) -> None:
    assert _real(tmp_path).decode_qr_text(object()) == "CCCD|x"


def test_decode_qr_unreadable_is_422(tmp_path) -> None:
    with pytest.raises(AppError) as exc:
        _real(tmp_path, qr=_qr_fail).decode_qr_text(object())
    assert _code(exc) == (ErrorCode.QR_UNREADABLE, 422)


def test_face_similarity_ok(tmp_path) -> None:
    assert _real(tmp_path).face_similarity(object(), object()) == 0.8


def test_face_similarity_preserves_precision_for_rule_engine(tmp_path) -> None:
    from app.services.rule_engine import check_face

    def precise(live, ref):
        return {"status": "ok", "similarity": 0.50004}

    score = _real(tmp_path, face=precise).face_similarity(object(), object())
    assert score == 0.50004
    assert check_face(score, 0.50002) is None
    assert check_face(round(score, 4), 0.50002) is not None


def test_real_verification_cannot_bypass_reference_provenance(tmp_path, monkeypatch) -> None:
    np = pytest.importorskip("numpy", reason="Kiểm tra pipeline Face thật cần NumPy tùy chọn")
    pytest.importorskip("cv2", reason="Cần OpenCV (gói AI)")
    pytest.importorskip("kiosk_ai", reason="Cần PYTHONPATH=ai")
    from kiosk_ai import pipeline

    monkeypatch.setattr(pipeline, "runtime_contract", lambda: {"pipeline_version": "synthetic"})
    monkeypatch.setattr(
        pipeline, "extract_face_embedding", lambda image: pytest.fail("no inference")
    )
    monkeypatch.setattr(pipeline, "verify_match", lambda *args: pytest.fail("no comparison"))
    vision = RealVisionClient(ai_loader=lambda: pipeline)
    with pytest.raises(AppError) as exc:
        vision.face_similarity(np.zeros((8, 8, 3), np.uint8), np.ones(512, np.float32))
    assert _code(exc) == (ErrorCode.INTERNAL_ERROR, 500)


@pytest.mark.parametrize("phase", ["warmup", "representation", "no_face"])
def test_real_face_error_classification_from_model_boundary(tmp_path, monkeypatch, phase, tmp_path_factory):
    import sys

    np = pytest.importorskip("numpy", reason="Kiểm tra pipeline Face thật cần NumPy tùy chọn")
    pytest.importorskip("cv2", reason="Cần OpenCV (gói AI)")
    pytest.importorskip("kiosk_ai", reason="Cần PYTHONPATH=ai")
    from app.services.embedding_store import load_embedding
    from kiosk_ai import pipeline
    from kiosk_ai.face import embedder, provenance, shared

    class FaceNotDetected(ValueError):
        pass

    from ai.tests.provenance_fixtures import configure_trust
    contract = configure_trust(tmp_path_factory.mktemp("vision-trust"), monkeypatch)
    for module in (pipeline, provenance, shared):
        monkeypatch.setattr(module, "runtime_contract", lambda: contract)
    provenance.save_reference(tmp_path / "ref.npy", np.ones(512, np.float32), contract)
    reference = load_embedding("ref.npy", data_dir=tmp_path)

    def warmup():
        if phase == "warmup":
            raise ValueError("synthetic initialization failure")

    def represent(**kwargs):
        if phase == "no_face":
            raise FaceNotDetected("synthetic detection failure")
        raise ValueError("synthetic representation failure")

    monkeypatch.setattr(embedder, "warmup_face_model", warmup)
    monkeypatch.setitem(
        sys.modules, "deepface.modules.exceptions", SimpleNamespace(FaceNotDetected=FaceNotDetected)
    )
    monkeypatch.setitem(
        sys.modules, "deepface", SimpleNamespace(DeepFace=SimpleNamespace(represent=represent))
    )
    vision = RealVisionClient(ai_loader=lambda: pipeline)
    with pytest.raises(AppError) as exc:
        vision.face_similarity(np.zeros((8, 8, 3), np.uint8), reference)
    expected = (
        (ErrorCode.FACE_NOT_DETECTED, 422)
        if phase == "no_face"
        else (ErrorCode.INTERNAL_ERROR, 500)
    )
    assert _code(exc) == expected


def test_face_not_detected_is_422(tmp_path) -> None:
    with pytest.raises(AppError) as exc:
        _real(tmp_path, face=_err("FACE_NOT_DETECTED")).face_similarity(object(), object())
    assert _code(exc) == (ErrorCode.FACE_NOT_DETECTED, 422)


def test_multiple_faces_is_422(tmp_path) -> None:
    with pytest.raises(AppError) as exc:
        _real(tmp_path, face=_err("MULTIPLE_FACES")).face_similarity(object(), object())
    assert _code(exc) == (ErrorCode.MULTIPLE_FACES, 422)


def test_model_error_is_500_not_fail(tmp_path) -> None:
    with pytest.raises(AppError) as exc:
        _real(tmp_path, face=_err("MODEL_ERROR")).face_similarity(object(), object())
    assert _code(exc) == (ErrorCode.INTERNAL_ERROR, 500)


def test_non_finite_similarity_is_500(tmp_path) -> None:
    def nan(live: object, ref: object) -> dict:
        return {"status": "ok", "similarity": float("nan")}

    with pytest.raises(AppError) as exc:
        _real(tmp_path, face=nan).face_similarity(object(), object())
    assert _code(exc) == (ErrorCode.INTERNAL_ERROR, 500)


def test_threshold_null_is_503(tmp_path) -> None:
    with pytest.raises(AppError) as exc:
        _real(tmp_path, threshold=None).face_threshold()
    assert _code(exc) == (ErrorCode.INTERNAL_ERROR, 503)


def test_threshold_value_loaded(tmp_path) -> None:
    assert _real(tmp_path, threshold=0.42).face_threshold() == 0.42


def test_threshold_missing_file_is_503(tmp_path) -> None:
    client = RealVisionClient(thresholds_path=tmp_path / "khong-co.json")
    with pytest.raises(AppError) as exc:
        client.face_threshold()
    assert _code(exc) == (ErrorCode.INTERNAL_ERROR, 503)


def test_ai_not_installed_is_503() -> None:
    with pytest.raises(AppError) as exc:
        _import_pipeline("kiosk_ai_khong_ton_tai.pipeline")
    assert _code(exc) == (ErrorCode.INTERNAL_ERROR, 503)


def test_real_liveness_not_wired_is_503(tmp_path) -> None:
    with pytest.raises(AppError) as exc:
        _real(tmp_path).liveness_passed([])
    assert _code(exc) == (ErrorCode.INTERNAL_ERROR, 503)


def test_stub_defaults() -> None:
    stub = StubVisionClient(qr_text="CCCD|x")
    assert stub.decode_qr_text(object()) == "CCCD|x"
    assert stub.face_similarity(object(), object()) >= stub.face_threshold()
    assert stub.liveness_passed([]) is True


def test_factory_stub_outside_dev_is_503(monkeypatch: pytest.MonkeyPatch) -> None:
    get_vision_client.cache_clear()
    monkeypatch.setattr(vision_client, "get_settings", lambda: Settings(app_env="prod"))
    with pytest.raises(AppError) as exc:
        get_vision_client()
    assert _code(exc) == (ErrorCode.INTERNAL_ERROR, 503)
    get_vision_client.cache_clear()


def test_factory_real_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    get_vision_client.cache_clear()
    monkeypatch.setattr(vision_client, "get_settings", lambda: Settings(vision_mode="real"))
    assert isinstance(get_vision_client(), RealVisionClient)
    get_vision_client.cache_clear()


@pytest.mark.parametrize("section", [None, {}, {"threshold": None}, {"threshold": "bad"}])
def test_warmup_rejects_invalid_face_threshold_before_model_loading(tmp_path, section):
    path = tmp_path / "thresholds.json"
    path.write_text(json.dumps({"face_verification": section}), encoding="utf-8")
    warmed = []
    client = RealVisionClient(thresholds_path=path, warmup_fn=lambda: warmed.append(True))
    with pytest.raises(AppError) as exc:
        client.warmup()
    assert _code(exc) == (ErrorCode.INTERNAL_ERROR, 503)
    assert warmed == []



def test_config_loader_delegates_to_ai_without_loading_extractor(monkeypatch):
    data = {"synthetic": "config"}
    config = object()
    def from_dict(actual):
        assert actual is data
        return config
    def load(name):
        assert name == "kiosk_ai.liveness.checker"
        return SimpleNamespace(LivenessConfig=SimpleNamespace(from_dict=from_dict))
    monkeypatch.setattr(vision_client, "_import_pipeline", load)
    assert vision_client._load_liveness_config(data) is config


@pytest.mark.parametrize("error", [ValueError, TypeError, OverflowError])
def test_config_validation_errors_are_503_before_any_model_boundary(tmp_path, error):
    path = tmp_path / "thresholds.json"
    path.write_text(json.dumps({"face_verification": {"threshold": 0.4}, "liveness": {}}),
                    encoding="utf-8")
    events = []
    def reject(data):
        raise error("synthetic-invalid-config")
    client = RealVisionClient(
        thresholds_path=path, config_loader=reject,
        kit_loader=lambda: events.append("kit"),
        model_preflight=lambda: events.append("assets"),
        warmup_fn=lambda: events.append("warmup"),
    )
    for operation in (client.warmup, lambda: client.liveness_passed([])):
        with pytest.raises(AppError) as exc:
            operation()
        assert _code(exc) == (ErrorCode.INTERNAL_ERROR, 503)
    assert events == []


@pytest.mark.parametrize("missing", [
    None, "arcface_weights.h5", "haarcascade_frontalface_default.xml",
    "haarcascade_eye.xml", "face_landmarker.task", "empty-landmarker",
])
def test_warmup_preflight_uses_ai_asset_paths_without_initializing_models(
    tmp_path, monkeypatch, missing, tmp_path_factory
):
    # Synthetic files only. Exercise the source resolver, not a duplicate path algorithm.
    pytest.importorskip("kiosk_ai.face.provenance", reason="Optional AI source integration")
    from kiosk_ai.face import provenance
    from kiosk_ai.liveness import landmarks

    from ai.tests.provenance_fixtures import configure_trust
    configure_trust(tmp_path_factory.mktemp("asset-test-trust"), monkeypatch)
    home = tmp_path / "model-home"
    weights = home / ".deepface/weights"
    weights.mkdir(parents=True)
    packaged = tmp_path / "contrib/cv2/data"
    packaged.mkdir(parents=True)
    task = tmp_path / "face_landmarker.task"
    paths = {
        "arcface_weights.h5": weights / "arcface_weights.h5",
        "haarcascade_frontalface_default.xml": packaged / "haarcascade_frontalface_default.xml",
        "haarcascade_eye.xml": weights / "haarcascade_eye.xml",
        "face_landmarker.task": task,
    }
    for name, path in paths.items():
        if name != missing:
            path.write_bytes(b"synthetic-not-a-model")
    if missing == "empty-landmarker":
        task.write_bytes(b"")
    monkeypatch.setenv("DEEPFACE_HOME", str(home))
    monkeypatch.setattr(provenance.importlib.metadata, "distribution",
                        lambda name: SimpleNamespace(locate_file=lambda rel: packaged.parent))
    monkeypatch.setattr(landmarks, "DEFAULT_MODEL_PATH", task)
    path = tmp_path / "thresholds.json"
    path.write_text(json.dumps({
        "face_verification": {"threshold": 0.4},
        "liveness": {"ear_threshold": 0.2, "min_consecutive_frames": 2,
                     "min_blinks": 1, "min_valid_frames": 30},
    }), encoding="utf-8")
    import hashlib
    import os
    manifest_path = Path(os.environ["EGATE_MODEL_MANIFEST"])
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for name in paths:
        expected_raw = b"synthetic-not-a-model"
        manifest["artifacts"][name].update(
            sha256=hashlib.sha256(expected_raw).hexdigest(), size=len(expected_raw)
        )
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setenv("EGATE_MODEL_MANIFEST_SHA256",
                      hashlib.sha256(manifest_path.read_bytes()).hexdigest())
    warmed = []
    client = RealVisionClient(thresholds_path=path, warmup_fn=lambda: warmed.append(True))
    if missing is None:
        client.warmup()
        assert warmed == [True]
    else:
        with pytest.raises(AppError) as exc:
            client.warmup()
        assert _code(exc) == (ErrorCode.INTERNAL_ERROR, 503)
        assert warmed == []


def test_default_warmup_import_is_deferred_until_preflight_passes(tmp_path, monkeypatch):
    path = tmp_path / "thresholds.json"
    path.write_text(json.dumps({"face_verification": {"threshold": 0.4}, "liveness": {}}),
                    encoding="utf-8")
    events = []
    def load(name):
        assert name == "kiosk_ai.face.embedder"
        events.append("import")
        return SimpleNamespace(warmup_face_model=lambda: events.append("warmup"))
    monkeypatch.setattr(vision_client, "_import_pipeline", load)
    client = RealVisionClient(
        thresholds_path=path,
        config_loader=lambda data: events.append("config"),
        model_preflight=lambda: events.append("assets"),
    )
    client.warmup()
    assert events == ["config", "assets", "import", "warmup"]


@pytest.mark.parametrize("missing", ["MODEL_MANIFEST", "RUNTIME_RECEIPT"])
def test_real_warmup_rejects_missing_provenance_before_model(
    tmp_path, tmp_path_factory, monkeypatch, missing
):
    pytest.importorskip("kiosk_ai")
    from ai.tests.provenance_fixtures import configure_trust
    configure_trust(tmp_path_factory.mktemp("preflight-trust"), monkeypatch)
    monkeypatch.delenv("EGATE_" + missing)
    config = {"face_verification": {"threshold": 0.4}, "liveness": {
        "ear_threshold": 0.2, "min_consecutive_frames": 2,
        "min_blinks": 1, "min_valid_frames": 30}}
    path = tmp_path / "thresholds.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    warmed = []
    client = RealVisionClient(thresholds_path=path, warmup_fn=lambda: warmed.append(True))
    with pytest.raises(AppError) as exc:
        client.warmup()
    assert _code(exc) == (ErrorCode.INTERNAL_ERROR, 503)
    assert warmed == []
