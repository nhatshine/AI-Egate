"""Synthetic loader/RECORD fixtures; no model initialization."""
import base64
import hashlib
import importlib.metadata as md
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _approval():
    return {"status": "APPROVED", "reviewer": "synthetic-reviewer",
            "decision_ref": "TEST-ONLY", "scope": "runtime", "approved_at": "test-time"}


@pytest.fixture
def installed(tmp_path, monkeypatch):
    from kiosk_ai.face import runtime_identity as identity
    root = tmp_path / "site"
    cv = root / "cv2"
    cv.mkdir(parents=True)
    native = cv / "arbitrary-loaded-binary.bin"
    native.write_bytes(b"synthetic-native-a")
    (cv / "__init__.py").write_bytes(b"wrapper-not-native")
    distributions = []
    for name in identity.DISTRIBUTIONS:
        meta = root / (name + ".dist-info")
        meta.mkdir()
        for filename in ("METADATA", "WHEEL", "RECORD"):
            (meta / filename).write_bytes((name + filename).encode())
        record = meta / "RECORD"
        if name == "opencv-contrib-python":
            digest = base64.urlsafe_b64encode(bytes.fromhex(_sha(native.read_bytes()))).decode().rstrip("=")
            record.write_text(f"cv2/{native.name},sha256={digest},{native.stat().st_size}\n")
        else:
            record.write_text("")
        class Distribution:
            def __init__(self, name, meta):
                self.metadata = {"Name": name}
                self.version = "synthetic.2"
                self._path = meta
            def locate_file(self, path):
                return root / path
        distributions.append(Distribution(name, meta))
    fake = SimpleNamespace(__file__=str(cv / "__init__.py"), __version__="synthetic-active",
                           getBuildInformation=lambda: "synthetic-build")
    monkeypatch.setitem(sys.modules, "cv2", fake)
    monkeypatch.setattr(identity, "_loaded_extension", lambda module: native)
    monkeypatch.setattr(md, "distributions", lambda: distributions)
    return identity, native, distributions


def test_native_is_loaded_binary_not_wrapper(installed):
    identity, native, _ = installed
    value = identity.active_identity()
    assert value["cv2"]["native_sha256"] == _sha(native.read_bytes())
    assert value["cv2"]["build_information_sha256"] == _sha(b"synthetic-build")
    assert value["cv2"]["active_version"] == "synthetic-active"
    assert value["distributions"]["retina-face"]["version"] == "synthetic.2"
    assert str(native.parent) not in json.dumps(value)


def test_same_version_changed_native_rejected(installed, tmp_path, monkeypatch):
    identity, native, distributions = installed
    expected = identity.active_identity()
    receipt = {"schema_version": 2, "approval": _approval(), "runtime_identity": expected,
               "source_receipts": {"C4-synthetic": "a" * 64}}
    path = tmp_path / "runtime.json"
    path.write_text(json.dumps(receipt), encoding="utf-8")
    monkeypatch.setenv("EGATE_RUNTIME_RECEIPT", str(path))
    monkeypatch.setenv("EGATE_RUNTIME_RECEIPT_SHA256", _sha(path.read_bytes()))
    assert identity.verified_runtime()[0] == expected
    native.write_bytes(b"synthetic-native-b")
    owner = next(d for d in distributions if d.metadata["Name"] == "opencv-contrib-python")
    digest = base64.urlsafe_b64encode(bytes.fromhex(_sha(native.read_bytes()))).decode().rstrip("=")
    (owner._path / "RECORD").write_text(f"cv2/{native.name},sha256={digest},{native.stat().st_size}\n")
    with pytest.raises(ValueError):
        identity.verified_runtime()


def test_competing_record_owner_even_without_opencv_name(installed):
    identity, _, distributions = installed
    identity.active_identity()  # Populate cached RECORD/claim indices first.
    owner = distributions[-1]
    (owner._path / "RECORD").write_text("cv2/rogue.dat,,\n")
    with pytest.raises(ValueError, match="owner"):
        identity.active_identity()


def test_record_native_digest_mismatch_rejected(installed):
    identity, native, _ = installed
    native.write_bytes(b"unapproved-change")
    with pytest.raises(ValueError):
        identity.active_identity()


@pytest.mark.parametrize("suffix", [None, ".synthetic-abi.pyd"])
def test_abi_requires_native_config_not_pyc_cache_tag(installed, monkeypatch, suffix):
    identity, _, _ = installed
    monkeypatch.setattr(identity.sysconfig, "get_config_var",
                        lambda name: suffix if name == "EXT_SUFFIX" else None)
    if suffix is None:
        with pytest.raises(ValueError):
            identity.active_identity()
    else:
        assert identity.active_identity()["python"]["abi"] == suffix


def test_unknown_loader_identity_fails_closed(monkeypatch):
    from kiosk_ai.face import runtime_identity as identity
    with pytest.raises(ValueError):
        identity._loaded_extension(SimpleNamespace(getBuildInformation=lambda: "not-native"))


def test_real_platform_native_address_probe_without_models():
    cv2 = pytest.importorskip("cv2")
    from kiosk_ai.face.runtime_identity import _loaded_extension
    path = _loaded_extension(cv2)
    assert isinstance(path, Path) and path.is_file()
    assert path != Path(cv2.__file__)


@pytest.mark.parametrize("result", ["absolute", "relative", "missing"])
def test_linux_dladdr_resolution_fails_closed_without_guessing(tmp_path, monkeypatch, result):
    import os
    cv2 = pytest.importorskip("cv2")
    from kiosk_ai.face import runtime_identity as identity
    image = tmp_path / "not-guessed-from-filename.bin"
    image.write_bytes(b"synthetic-ELF-placeholder")
    class Dladdr:
        def __call__(self, address, output):
            assert address
            if result == "missing":
                return 0
            output._obj.filename = os.fsencode(str(image) if result == "absolute" else "relative.so")
            return 1
    monkeypatch.setattr(identity.sys, "platform", "linux")
    monkeypatch.setattr(identity.ctypes, "CDLL", lambda *args: SimpleNamespace(dladdr=Dladdr()))
    monkeypatch.setattr(identity, "_check_linux_mapping", lambda address, path: None, raising=False)
    if result == "absolute":
        assert identity._loaded_extension(cv2) == image
    else:
        with pytest.raises(ValueError):
            identity._loaded_extension(cv2)


@pytest.mark.parametrize("change", ["valid", "inode", "deleted", "unmapped"])
def test_linux_mapping_identity_prevents_hashing_replaced_disk_image(tmp_path, monkeypatch, change):
    from kiosk_ai.face import runtime_identity as identity
    image = tmp_path / "synthetic-image"
    image.write_bytes(b"synthetic-not-ELF")
    inode = image.stat().st_ino + (1 if change == "inode" else 0)
    line = f"1000-2000 r-xp 00000000 01:02 {inode} synthetic-image"
    if change == "deleted":
        line += " (deleted)"
    monkeypatch.setattr(identity, "_linux_maps", lambda: line, raising=False)
    monkeypatch.setattr(identity.os, "major", lambda device: 1, raising=False)
    monkeypatch.setattr(identity.os, "minor", lambda device: 2, raising=False)
    address = 0x3000 if change == "unmapped" else 0x1800
    if change == "valid":
        identity._check_linux_mapping(address, image)
    else:
        with pytest.raises(ValueError):
            identity._check_linux_mapping(address, image)
