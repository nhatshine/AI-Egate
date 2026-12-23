"""Shared synthetic-only trust configuration for Face/Backend tests."""
import hashlib
import json
from types import SimpleNamespace


def configure_trust(root, monkeypatch, cv_root=None):
    from kiosk_ai.face import provenance, runtime_identity
    from kiosk_ai.face.model_manifest import MODEL_NAMES
    from kiosk_ai.liveness import landmarks
    root.mkdir(parents=True, exist_ok=True)
    weights = root / ".deepface/weights"
    weights.mkdir(parents=True, exist_ok=True)
    artifacts = {}
    for name in MODEL_NAMES:
        raw = ("synthetic-not-model:" + name).encode()
        path = root / name if name.endswith(".task") else weights / name
        if cv_root is not None and name.startswith("haarcascade"):
            packaged = cv_root / "cv2/data" / name
            if packaged.is_file():
                path = packaged
        path.write_bytes(raw)
        artifacts[name] = {"artifact_id": "TEST:" + name, "source_ref": "TEST:source",
                           "rights_ref": "TEST:rights", "license_ref": "TEST:license",
                           "size": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
    def approval(scope):
        return {"status": "APPROVED", "scope": scope, "reviewer": "synthetic-reviewer",
                "decision_ref": "TEST:approval", "approved_at": "test-time"}
    manifest = {"schema_version": 1, "approval": approval("models"), "artifacts": artifacts}
    identity = {
        "python": {"version": "synthetic", "abi": "synthetic", "implementation": "CPython"},
        "platform": {"os": "TEST", "release": "synthetic", "architecture": "synthetic"},
        "distributions": {n: {"version": "synthetic.2", "metadata_sha256": "a" * 64,
                               "wheel_metadata_sha256": "b" * 64, "record_sha256": "c" * 64}
                          for n in runtime_identity.DISTRIBUTIONS},
        "cv2": {"active_version": "synthetic", "native_sha256": "d" * 64,
                "build_information_sha256": "e" * 64, "record_owner": "opencv-contrib-python"},
    }
    receipt = {"schema_version": 2, "approval": approval("runtime"), "runtime_identity": identity,
               "source_receipts": {"TEST-C4-reference": "f" * 64}}
    for kind, value in (("MODEL_MANIFEST", manifest), ("RUNTIME_RECEIPT", receipt)):
        path = root / (kind + ".json")
        path.write_text(json.dumps(value), encoding="utf-8")
        monkeypatch.setenv("EGATE_" + kind, str(path))
        monkeypatch.setenv("EGATE_" + kind + "_SHA256", hashlib.sha256(path.read_bytes()).hexdigest())
    monkeypatch.setenv("DEEPFACE_HOME", str(root))
    monkeypatch.setattr(landmarks, "DEFAULT_MODEL_PATH", root / "face_landmarker.task")
    original = provenance.importlib.metadata.distribution
    monkeypatch.setattr(provenance.importlib.metadata, "distribution",
                        lambda name: SimpleNamespace(locate_file=lambda rel: (cv_root or root) / rel)
                        if name == "opencv-contrib-python" else original(name))
    monkeypatch.setattr(runtime_identity, "active_identity", lambda: identity)
    return provenance.runtime_contract()
