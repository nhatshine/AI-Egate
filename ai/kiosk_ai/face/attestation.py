"""Bounded, pinned trust inputs. Pins must come from trusted deployment configuration."""
import hashlib
import json
import os
import re
from functools import lru_cache
from pathlib import Path


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode("utf-8")


def sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def digest_string(value) -> bool:
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None


def file_identity(path: Path) -> tuple:
    if path.is_symlink() or not path.is_file():
        raise ValueError("Untrusted artifact file")
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


@lru_cache(maxsize=256)
def file_sha(path: Path, identity: tuple) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    if file_identity(path) != identity:
        raise ValueError("Artifact changed during hashing")
    return digest.hexdigest()


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Metadata có khóa trùng")
        result[key] = value
    return result


def bounded_read(path: Path) -> bytes:
    before = file_identity(path)
    with path.open("rb") as stream:
        raw = stream.read(65537)
    if len(raw) > 65536 or file_identity(path) != before:
        raise ValueError("Artifact too large or changed")
    return raw


def strict_json(raw: bytes):
    def invalid(value):
        raise ValueError("Nonfinite JSON number")
    return json.loads(raw, object_pairs_hook=unique_object, parse_constant=invalid)


def load_pinned(kind: str) -> tuple[dict, str]:
    path = os.environ.get("EGATE_" + kind)
    pin = os.environ.get("EGATE_" + kind + "_SHA256")
    if not path or not digest_string(pin):
        raise ValueError("Missing configured approved " + kind)
    raw = bounded_read(Path(path))
    if sha256(raw) != pin:
        raise ValueError("Trusted artifact digest mismatch")
    value = strict_json(raw)
    approval = value.get("approval") if isinstance(value, dict) else None
    scope = "runtime" if kind == "RUNTIME_RECEIPT" else "models"
    if (not isinstance(approval, dict) or approval.get("status") != "APPROVED"
            or approval.get("scope") != scope
            or any(not isinstance(approval.get(k), str) or not approval[k].strip()
                   for k in ("reviewer", "decision_ref", "approved_at"))):
        raise ValueError("Invalid artifact approval")
    return value, pin
