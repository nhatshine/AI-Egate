"""Test scripts/ops/check_offline.py (không gọi mạng thật, không cần Docker)."""

import importlib.util
import sys
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "ops" / "check_offline.py"


def _load():
    spec = importlib.util.spec_from_file_location("check_offline", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_offline"] = module
    spec.loader.exec_module(module)
    return module


co = _load()


def _offline(monkeypatch):
    monkeypatch.setattr(co, "is_reachable", lambda host, port, timeout=2.0: False)
    monkeypatch.setattr(co, "resolves", lambda host: False)


def test_network_dat_khi_khong_ra_duoc_internet(monkeypatch):
    _offline(monkeypatch)
    assert all(r.ok for r in co.check_network())


def test_network_fail_khi_ket_noi_duoc(monkeypatch):
    monkeypatch.setattr(co, "is_reachable", lambda host, port, timeout=2.0: True)
    monkeypatch.setattr(co, "resolves", lambda host: False)
    assert any(not r.ok for r in co.check_network())


def test_network_fail_khi_dns_van_chay(monkeypatch):
    monkeypatch.setattr(co, "is_reachable", lambda host, port, timeout=2.0: False)
    monkeypatch.setattr(co, "resolves", lambda host: True)
    assert any(not r.ok for r in co.check_network())


def test_model_thieu_thi_fail(monkeypatch, tmp_path):
    monkeypatch.setenv("DEEPFACE_HOME", str(tmp_path))
    results = co.check_model_files(tmp_path)
    assert len(results) == 2
    assert all(not r.ok for r in results)


def test_model_du_thi_dat(monkeypatch, tmp_path):
    monkeypatch.setenv("DEEPFACE_HOME", str(tmp_path))
    landmark = tmp_path / "models" / "face_landmarker.task"
    weights = tmp_path / ".deepface" / "weights" / "arcface_weights.h5"
    for path in (landmark, weights):
        path.parent.mkdir(parents=True)
        path.write_bytes(b"x")
    assert all(r.ok for r in co.check_model_files(tmp_path))


def test_main_exit_0_khi_offline(monkeypatch):
    _offline(monkeypatch)
    assert co.main(["--skip-models"]) == 0


def test_main_exit_1_khi_con_internet(monkeypatch):
    monkeypatch.setattr(co, "is_reachable", lambda host, port, timeout=2.0: True)
    monkeypatch.setattr(co, "resolves", lambda host: True)
    assert co.main(["--skip-models"]) == 1