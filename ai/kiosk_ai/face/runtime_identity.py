"""Loaded native identity and RECORD ownership, independent of model initialization."""
import base64
import csv
import ctypes
import importlib.metadata as md
import io
import os
import platform
import sys
import sysconfig
from functools import lru_cache
from pathlib import Path
from types import BuiltinFunctionType

from .attestation import (
    canonical,
    digest_string,
    file_identity,
    file_sha,
    load_pinned,
    sha256,
)

DISTRIBUTIONS = ("deepface", "retina-face", "tensorflow", "keras", "tf-keras",
                 "numpy", "scipy", "opencv-contrib-python", "mediapipe")


def _linux_maps() -> str:
    return Path("/proc/self/maps").read_text(encoding="utf-8")


def _check_linux_mapping(address: int, path: Path) -> None:
    # dladdr's pathname can name a replacement inode after an atomic file update.
    # Hashing that replacement would not identify the image executing this address.
    stamp = file_identity(path)
    stat = path.stat()
    matches = []
    for line in _linux_maps().splitlines():
        fields = line.split(maxsplit=5)
        start, end = (int(part, 16) for part in fields[0].split("-"))
        if start <= address < end:
            matches.append(fields)
    if len(matches) != 1:
        raise ValueError("Cannot identify native memory mapping")
    fields = matches[0]
    device = tuple(int(part, 16) for part in fields[3].split(":"))
    if ("x" not in fields[1] or int(fields[4]) != stat.st_ino
            or device != (os.major(stat.st_dev), os.minor(stat.st_dev))
            or fields[-1].endswith(" (deleted)") or file_identity(path) != stamp):
        raise ValueError("Loaded native image differs from disk inode")


def _loaded_extension(module) -> Path:
    # Locate the image that owns the actual exported CPython C function address.
    # Neither __file__ nor a search for a plausible .so/.pyd establishes this.
    function = module.getBuildInformation
    if not isinstance(function, BuiltinFunctionType):
        raise ValueError("Cannot identify native cv2 function")  # noqa: TRY004 -- fail-closed gate
    getter = ctypes.pythonapi.PyCFunction_GetFunction
    getter.argtypes = [ctypes.py_object]
    getter.restype = ctypes.c_void_p
    address = getter(function)
    if not address:
        raise ValueError("Missing native function address")
    if sys.platform == "win32":
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = wintypes.HMODULE()
        kernel.GetModuleHandleExW.argtypes = [wintypes.DWORD, ctypes.c_void_p,
                                            ctypes.POINTER(wintypes.HMODULE)]
        kernel.GetModuleHandleExW.restype = wintypes.BOOL
        if not kernel.GetModuleHandleExW(0x6, address, ctypes.byref(handle)):
            raise ValueError("Cannot resolve loaded native image")
        buffer = ctypes.create_unicode_buffer(32768)
        kernel.GetModuleFileNameW.argtypes = [wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD]
        size = kernel.GetModuleFileNameW(handle, buffer, len(buffer))
        if not size or size >= len(buffer):
            raise ValueError("Cannot resolve native image path")
        path = Path(buffer.value)
    elif sys.platform.startswith("linux"):
        class DlInfo(ctypes.Structure):
            _fields_ = [("filename", ctypes.c_char_p), ("base", ctypes.c_void_p),
                        ("symbol", ctypes.c_char_p), ("symbol_address", ctypes.c_void_p)]
        library = ctypes.CDLL(None)
        info = DlInfo()
        library.dladdr.argtypes = [ctypes.c_void_p, ctypes.POINTER(DlInfo)]
        library.dladdr.restype = ctypes.c_int
        if not library.dladdr(address, ctypes.byref(info)) or not info.filename:
            raise ValueError("Cannot resolve loaded ELF image")
        path = Path(os.fsdecode(info.filename))
    else:
        raise ValueError("Unsupported native loader")
    if not path.is_absolute():
        raise ValueError("Loader returned a relative image path")
    file_identity(path)
    if sys.platform.startswith("linux"):
        _check_linux_mapping(address, path)
    return path.resolve()


@lru_cache(maxsize=512)
def _records(path: Path, identity: tuple):
    rows = tuple(tuple(row) for row in csv.reader(io.StringIO(path.read_text(encoding="utf-8"))))
    if file_identity(path) != identity:
        raise ValueError("RECORD changed during reading")
    return rows


@lru_cache(maxsize=512)
def _cv2_claims(base: Path, record: Path, stamp: tuple, root: Path):
    candidates = []
    for row in _records(record, stamp):
        if len(row) != 3:
            raise ValueError("Invalid RECORD")
        # RECORD describes installed destinations, not aliases to arbitrary data.
        path = Path(os.path.abspath(base / row[0]))
        if path.is_relative_to(root):
            candidates.append((path, row[1], row[2]))
    return tuple(candidates)


def active_identity() -> dict:
    import cv2
    abi = sysconfig.get_config_var("SOABI") or sysconfig.get_config_var("EXT_SUFFIX")
    if not isinstance(abi, str) or not abi:
        raise ValueError("Cannot establish native Python ABI")
    native = _loaded_extension(cv2)
    native_stat = file_identity(native)
    native_hash = file_sha(native, native_stat)
    root = Path(cv2.__file__).resolve().parent
    if not native.is_relative_to(root):
        raise ValueError("Native image outside active cv2 package")
    owners = []
    identities = {}
    snapshots = []
    for distribution in md.distributions():
        metadata = Path(distribution._path)
        metadata_stamp = file_identity(metadata / "METADATA")
        snapshots.append((metadata / "METADATA", metadata_stamp))
        name = distribution.metadata["Name"].lower().replace("_", "-")
        record = metadata / "RECORD"
        if not record.is_file():
            raise ValueError("Cannot establish sole owner without RECORD")
        claims = []
        base = Path(distribution.locate_file("")).resolve()
        record_stamp = file_identity(record)
        snapshots.append((record, record_stamp))
        for path, digest, size in _cv2_claims(base, record, record_stamp, root):
            resolved = path.resolve()
            if resolved != path or not resolved.is_relative_to(root):
                raise ValueError("Aliased cv2 RECORD destination")
            claims.append((resolved, digest, size))
        if claims:
            owners.append((name, claims))
        if name in DISTRIBUTIONS:
            if name in identities:
                raise ValueError("Duplicate distribution identity")
            identities[name] = {"version": distribution.version}
            for key, filename in [("metadata_sha256", "METADATA"),
                                  ("wheel_metadata_sha256", "WHEEL"),
                                  ("record_sha256", "RECORD")]:
                path = metadata / filename
                stamp = file_identity(path)
                snapshots.append((path, stamp))
                identities[name][key] = file_sha(path, stamp)
    if len(owners) != 1 or owners[0][0] != "opencv-contrib-python":
        raise ValueError("cv2 sole-owner RECORD gate failed")
    claims = [row for row in owners[0][1] if row[0] == native]
    expected = "sha256=" + base64.urlsafe_b64encode(bytes.fromhex(native_hash)).decode().rstrip("=")
    if len(claims) != 1 or claims[0][1:] != (expected, str(native_stat[2])):
        raise ValueError("Loaded native image does not match owner RECORD")
    if set(identities) != set(DISTRIBUTIONS):
        raise ValueError("Missing required distribution")
    if (file_identity(native) != native_stat or _loaded_extension(cv2) != native
            or any(file_identity(path) != stamp for path, stamp in snapshots)):
        raise ValueError("Native image or distribution metadata changed")
    return {
        "python": {"version": platform.python_version(),
                   "implementation": platform.python_implementation(),
                   "abi": abi},
        "platform": {"os": platform.system(), "release": platform.release(),
                     "architecture": platform.machine()},
        "distributions": identities,
        "cv2": {"active_version": cv2.__version__, "native_sha256": native_hash,
                "build_information_sha256": sha256(cv2.getBuildInformation().encode("utf-8")),
                "record_owner": owners[0][0]},
    }


def validate_runtime_identity(identity: dict) -> None:
    """Accept exactly the nested data structure emitted by active_identity()."""
    def exact_keys(value, keys):
        if type(value) is not dict or set(value) != set(keys):
            raise ValueError("Invalid runtime identity structure")

    def text(value):
        if type(value) is not str or not value.strip():
            raise ValueError("Invalid runtime identity text")

    def digest(value):
        text(value)
        if not digest_string(value):
            raise ValueError("Invalid runtime identity digest")

    exact_keys(identity, ("python", "platform", "distributions", "cv2"))
    for section, keys in (("python", ("version", "implementation", "abi")),
                          ("platform", ("os", "release", "architecture"))):
        exact_keys(identity[section], keys)
        for value in identity[section].values():
            text(value)
    exact_keys(identity["distributions"], DISTRIBUTIONS)
    for entry in identity["distributions"].values():
        exact_keys(entry, ("version", "metadata_sha256", "wheel_metadata_sha256", "record_sha256"))
        text(entry["version"])
        for key in ("metadata_sha256", "wheel_metadata_sha256", "record_sha256"):
            digest(entry[key])
    cv = identity["cv2"]
    exact_keys(cv, ("active_version", "native_sha256", "build_information_sha256", "record_owner"))
    text(cv["active_version"])
    digest(cv["native_sha256"])
    digest(cv["build_information_sha256"])
    text(cv["record_owner"])
    if cv["record_owner"] != "opencv-contrib-python":
        raise ValueError("Invalid runtime identity cv2 owner")


def approved_receipt() -> tuple[dict, str]:
    receipt, digest = load_pinned("RUNTIME_RECEIPT")
    sources = receipt.get("source_receipts")
    if (type(receipt.get("schema_version")) is not int or receipt["schema_version"] != 2
            or not isinstance(receipt.get("runtime_identity"), dict)
            or not isinstance(sources, dict) or not sources
            or any(not digest_string(value) for value in sources.values())):
        raise ValueError("Invalid approved runtime receipt")
    validate_runtime_identity(receipt["runtime_identity"])
    return receipt, digest


def verified_runtime() -> tuple[dict, str]:
    receipt, digest = approved_receipt()
    actual = active_identity()
    if canonical(actual) != canonical(receipt["runtime_identity"]):
        raise ValueError("Active runtime differs from approved receipt")
    return actual, digest
