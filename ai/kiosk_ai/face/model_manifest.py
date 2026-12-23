"""Approved model identities; paths always come from the existing source resolvers."""
from .attestation import digest_string, file_identity, file_sha, load_pinned

MODEL_NAMES = frozenset(("arcface_weights.h5", "haarcascade_frontalface_default.xml",
                         "haarcascade_eye.xml", "face_landmarker.task"))


def approved_manifest() -> tuple[dict, str]:
    manifest, digest = load_pinned("MODEL_MANIFEST")
    entries = manifest.get("artifacts")
    if (set(manifest) != {"schema_version", "approval", "artifacts"}
            or type(manifest["schema_version"]) is not int or manifest["schema_version"] != 1
            or not isinstance(entries, dict) or set(entries) != MODEL_NAMES):
        raise ValueError("Invalid approved model manifest")
    for entry in entries.values():
        if (not isinstance(entry, dict)
                or set(entry) != {"artifact_id", "sha256", "size", "source_ref",
                                  "rights_ref", "license_ref"}
                or not digest_string(entry["sha256"])
                or type(entry["size"]) is not int or entry["size"] < 1
                or any(not isinstance(entry[k], str) or not entry[k].strip()
                       for k in ("artifact_id", "source_ref", "rights_ref", "license_ref"))):
            raise ValueError("Missing approved artifact identity/source/rights")
    return manifest, digest


def verified_models(model_home=None) -> tuple[dict, str]:
    from ..liveness.landmarks import DEFAULT_MODEL_PATH
    from .model_paths import resolve_weights
    manifest, digest = approved_manifest()
    paths = {**resolve_weights(model_home), "face_landmarker.task": DEFAULT_MODEL_PATH}
    before = {name: file_identity(path) for name, path in paths.items()}
    hashes = {}
    for name, path in paths.items():
        expected = manifest["artifacts"][name]
        actual = file_sha(path, before[name])
        if before[name][2] != expected["size"] or actual != expected["sha256"]:
            raise ValueError("Model does not match approved hash/size")
        hashes[name] = actual
    if any(file_identity(paths[name]) != stamp for name, stamp in before.items()):
        raise ValueError("Model changed during validation")
    return hashes, digest
