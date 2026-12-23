"""Artifact tham chiếu nội bộ. Checksum không xác thực người tạo hoặc danh tính."""

from __future__ import annotations

import io
import os
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .attestation import canonical, sha256, strict_json
from .model_manifest import approved_manifest, verified_models
from .model_paths import importlib, resolve_weights  # noqa: F401 -- legacy resolver/namespace exports
from .runtime_identity import approved_receipt, validate_runtime_identity, verified_runtime

CONTRACT_SCHEMA = "aiegate-face-execution-v2"
PIPELINE_VERSION = "aiegate-face-clahe-arcface-v1"
REPRESENT_OPTIONS = {
    "model_name": "ArcFace",
    "detector_backend": "opencv",
    "align": True,
    "normalization": "base",
    "enforce_detection": True,
    "expand_percentage": 0,
    "anti_spoofing": False,
}


def _preprocessing_contract() -> dict:
    return {
        "input": "BGR",
        "clahe": {
            "color_space": "LAB",
            "channel": "L",
            "clip_limit": 2.0,
            "tile_grid_size": [8, 8],
        },
        "resize": "aspect-preserving-black-pad-112x112",
        "input_normalization": "base-[0,1]",
        "embedding_dtype": "float32",
    }


def runtime_contract(model_home: Path | None = None) -> dict:
    """Chỉ đọc metadata/model offline; không import DeepFace hay tải file."""
    engine = os.environ.get("DEEPFACE_BACKEND_ENGINE", "tensorflow").strip().lower()
    if engine != "tensorflow":
        raise ValueError("Pipeline này chỉ hỗ trợ engine TensorFlow đã khảo sát")
    hashes, manifest_digest = verified_models(model_home)
    identity, receipt_digest = verified_runtime()
    if verified_models(model_home) != (hashes, manifest_digest):
        raise ValueError("Model manifest changed during runtime validation")
    versions = {name: data["version"] for name, data in identity["distributions"].items()}
    execution = {
        "pipeline_version": PIPELINE_VERSION,
        "preprocessing": _preprocessing_contract(),
        "representation": dict(REPRESENT_OPTIONS),
        "engine": engine,
        "versions": versions,
        # DeepFace 0.0.104 ép giá trị này khi import; ghi cấu hình hiệu lực,
        # tránh fingerprint đổi từ 'unset' sang '1' sau lần import đầu tiên.
        "tf_use_legacy_keras": "1",
        "weights": hashes,
        "runtime_identity": identity,
        "model_manifest_sha256": manifest_digest,
    }
    return {"contract_schema": CONTRACT_SCHEMA, "execution_contract": execution,
            "supply_chain_receipt_sha256": receipt_digest}


def validate_vector(vector, *, require_float32: bool = False) -> np.ndarray:
    raw = np.asarray(vector)
    if raw.dtype.kind not in "fiu":
        raise ValueError("Embedding phải chứa số thực")
    if require_float32 and raw.dtype != np.dtype("float32"):
        raise ValueError("Embedding phải là float32")
    value = np.asarray(raw, dtype=np.float32)
    if (
        value.shape != (512,)
        or not np.isfinite(value).all()
        or np.linalg.norm(value.astype(np.float64)) == 0
    ):
        raise ValueError("Embedding phải hữu hạn, 512 chiều và norm khác zero")
    return value


@dataclass(frozen=True)
class ReferenceArtifact:
    """Giữ bytes bất biến để kiểm lại trước so khớp, không tin cờ 'validated'."""

    embedding: bytes
    metadata: bytes


def sidecar(path: Path) -> Path:
    return path.with_name(path.name + ".meta.json")


def _read_bounded(path: Path) -> bytes:
    if path.is_symlink():
        raise ValueError("Không chấp nhận artifact symlink")
    with path.open("rb") as stream:
        data = stream.read(65537)
    if len(data) > 65536:
        raise ValueError("Artifact quá lớn")
    return data


def _validated_contract(expected: dict) -> dict:
    if (not isinstance(expected, dict)
            or set(expected) != {"contract_schema", "execution_contract",
                                 "supply_chain_receipt_sha256"}
            or expected["contract_schema"] != CONTRACT_SCHEMA):
        raise ValueError("Unsupported execution contract")
    execution = expected["execution_contract"]
    keys = {"pipeline_version", "preprocessing", "representation", "engine", "versions",
            "tf_use_legacy_keras", "weights", "runtime_identity", "model_manifest_sha256"}
    if not isinstance(execution, dict) or set(execution) != keys:
        raise ValueError("Invalid execution contract fields")
    validate_runtime_identity(execution["runtime_identity"])
    if (execution["pipeline_version"] != PIPELINE_VERSION
            or canonical(execution["preprocessing"]) != canonical(_preprocessing_contract())
            or canonical(execution["representation"]) != canonical(REPRESENT_OPTIONS)
            or execution["engine"] != "tensorflow" or execution["tf_use_legacy_keras"] != "1"):
        raise ValueError("Unexpected pipeline/preprocessing metadata")
    receipt, receipt_digest = approved_receipt()
    manifest, manifest_digest = approved_manifest()
    if (expected["supply_chain_receipt_sha256"] != receipt_digest
            or canonical(execution["runtime_identity"]) != canonical(receipt["runtime_identity"])
            or execution["model_manifest_sha256"] != manifest_digest
            or execution["weights"] != {n: x["sha256"] for n, x in manifest["artifacts"].items()}
            or execution["versions"] != {n: x["version"] for n, x in
                                          receipt["runtime_identity"]["distributions"].items()}):
        raise ValueError("Contract does not match configured trusted receipt/manifest")
    def no_paths(value):
        if isinstance(value, dict):
            for key, item in value.items():
                no_paths(key)
                no_paths(item)
        elif isinstance(value, list):
            for item in value:
                no_paths(item)
        elif isinstance(value, str) and ("/" in value or "\\" in value):
            raise ValueError("Machine/image paths are forbidden in execution identity")
    no_paths(execution)
    canonical(execution)  # Reject NaN/Infinity before creating any output.
    return execution


def read_reference(path: Path) -> ReferenceArtifact:
    return ReferenceArtifact(_read_bounded(path), _read_bounded(sidecar(path)))


def validate_reference(artifact: ReferenceArtifact, expected: dict) -> np.ndarray:
    if not isinstance(artifact, ReferenceArtifact):
        raise TypeError("Bắt buộc artifact tham chiếu có provenance")
    if len(artifact.metadata) > 65536 or len(artifact.embedding) > 65536:
        raise ValueError("Artifact quá lớn")
    record = strict_json(artifact.metadata)
    execution = _validated_contract(expected)
    if (
        not isinstance(record, dict)
        or set(record) != {"schema_version", "contract_schema", "embedding_sha256",
                              "execution_contract", "execution_contract_sha256",
                              "supply_chain_receipt_sha256"}
        or type(record["schema_version"]) is not int
        or record["schema_version"] != 2
        or record["contract_schema"] != CONTRACT_SCHEMA
        or canonical(record["execution_contract"]) != canonical(execution)
        or record["execution_contract_sha256"] != sha256(canonical(execution))
        or record["supply_chain_receipt_sha256"] != expected["supply_chain_receipt_sha256"]
        or record["embedding_sha256"] != sha256(artifact.embedding)
    ):
        raise ValueError("Metadata/hash không tương thích runtime")
    # Kiểm header trước khi NumPy cấp phát theo shape do file khai báo.
    # Writer của pipeline tạo NPY 1.0 cho vector nhỏ này.
    stream = io.BytesIO(artifact.embedding)
    try:
        if np.lib.format.read_magic(stream) != (1, 0):
            raise ValueError("Chỉ nhận NPY 1.0 do pipeline tạo")
        shape, fortran, dtype = np.lib.format.read_array_header_1_0(stream, max_header_size=4096)
        if (
            shape != (512,)
            or fortran
            or dtype != np.dtype("float32")
            or len(artifact.embedding) - stream.tell() != 512 * 4
        ):
            raise ValueError("Header/kích thước embedding không hợp lệ")
        stream.seek(0)
        vector = np.load(stream, allow_pickle=False)
    except (EOFError, OSError) as exc:
        raise ValueError("Không đọc được embedding NPY") from exc
    return validate_vector(vector, require_float32=True)


def save_reference(path: Path, vector, contract: dict) -> None:
    """Ghi độc quyền. Lỗi giữa hai file để lại artifact chưa hoàn tất, bị từ chối."""
    if path.suffix != ".npy":
        raise ValueError("Đầu ra phải là .npy")
    meta = sidecar(path)
    if path.exists() or path.is_symlink() or meta.exists() or meta.is_symlink():
        raise FileExistsError("Embedding hoặc metadata đã tồn tại")
    data = io.BytesIO()
    np.save(data, validate_vector(vector), allow_pickle=False)
    raw = data.getvalue()
    execution = _validated_contract(contract)
    record = {"schema_version": 2, "contract_schema": CONTRACT_SCHEMA,
              "embedding_sha256": sha256(raw), "execution_contract": execution,
              "execution_contract_sha256": sha256(canonical(execution)),
              "supply_chain_receipt_sha256": contract["supply_chain_receipt_sha256"]}
    encoded = canonical(record)
    # Serialize/validate trước khi tạo bất kỳ file nào.
    validate_reference(ReferenceArtifact(raw, encoded), contract)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
        stream.write(raw)
    with os.fdopen(os.open(meta, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
        stream.write(encoded)
