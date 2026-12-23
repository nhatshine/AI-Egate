"""Approved manifests in this file are synthetic test permissions only."""
import hashlib
import json
from types import SimpleNamespace

import pytest

NAMES = ("arcface_weights.h5", "haarcascade_frontalface_default.xml",
         "haarcascade_eye.xml", "face_landmarker.task")


@pytest.fixture
def models(tmp_path, monkeypatch):
    from kiosk_ai.face import model_paths
    from kiosk_ai.liveness import landmarks
    weights = tmp_path / ".deepface/weights"
    weights.mkdir(parents=True)
    paths = {n: weights / n for n in NAMES[:3]}
    paths[NAMES[3]] = tmp_path / NAMES[3]
    artifacts = {}
    for name, path in paths.items():
        raw = ("synthetic-not-a-model:" + name).encode()
        path.write_bytes(raw)
        artifacts[name] = {"artifact_id": "TEST:" + name, "sha256": hashlib.sha256(raw).hexdigest(),
                           "size": len(raw), "source_ref": "TEST:source",
                           "rights_ref": "TEST:permission", "license_ref": "TEST:license"}
    manifest = {"schema_version": 1, "artifacts": artifacts,
                "approval": {"status": "APPROVED", "scope": "models", "reviewer": "test",
                             "approved_at": "test-time", "decision_ref": "TEST:approval"}}
    path = tmp_path / "manifest.json"
    def configure():
        path.write_text(json.dumps(manifest), encoding="utf-8")
        monkeypatch.setenv("EGATE_MODEL_MANIFEST", str(path))
        monkeypatch.setenv("EGATE_MODEL_MANIFEST_SHA256", hashlib.sha256(path.read_bytes()).hexdigest())
    configure()
    monkeypatch.setenv("DEEPFACE_HOME", str(tmp_path))
    monkeypatch.setattr(landmarks, "DEFAULT_MODEL_PATH", paths[NAMES[3]])
    original = model_paths.importlib.metadata.distribution
    monkeypatch.setattr(model_paths.importlib.metadata, "distribution",
                        lambda name: SimpleNamespace(locate_file=lambda rel: tmp_path / rel)
                        if name == "opencv-contrib-python" else original(name))
    return manifest, paths, configure, path


def test_approved_synthetic_models_verify_and_detect_mutation(models):
    from kiosk_ai.face.model_manifest import verified_models
    _, paths, _, _ = models
    hashes, digest = verified_models()
    assert set(hashes) == set(NAMES) and len(digest) == 64
    paths[NAMES[0]].write_bytes(b"changed")
    with pytest.raises(ValueError):
        verified_models()


@pytest.mark.parametrize("change", ["missing_entry", "hash", "size", "rights", "approval", "version"])
def test_invalid_manifest_fails_closed(models, change):
    from kiosk_ai.face.model_manifest import verified_models
    manifest, _, configure, _ = models
    if change == "missing_entry":
        del manifest["artifacts"][NAMES[3]]
    elif change == "hash":
        manifest["artifacts"][NAMES[0]]["sha256"] = "a" * 64
    elif change == "size":
        manifest["artifacts"][NAMES[0]]["size"] += 1
    elif change == "rights":
        manifest["artifacts"][NAMES[0]]["rights_ref"] = ""
    elif change == "approval":
        manifest["approval"]["status"] = "PROPOSED"
    else:
        manifest["schema_version"] = 99
    configure()
    with pytest.raises(ValueError):
        verified_models()


@pytest.mark.parametrize("name", NAMES)
def test_missing_asset_fails_closed(models, name):
    from kiosk_ai.face.model_manifest import verified_models
    _, paths, _, _ = models
    paths[name].unlink()
    with pytest.raises((ValueError, OSError)):
        verified_models()


def test_manifest_pin_is_trusted_not_just_64_characters(models, monkeypatch):
    from kiosk_ai.face.model_manifest import verified_models
    monkeypatch.setenv("EGATE_MODEL_MANIFEST_SHA256", "b" * 64)
    with pytest.raises(ValueError):
        verified_models()


def test_missing_manifest_configuration_fails_before_asset_access(monkeypatch):
    from kiosk_ai.face.model_manifest import verified_models
    monkeypatch.delenv("EGATE_MODEL_MANIFEST", raising=False)
    with pytest.raises(ValueError):
        verified_models()
