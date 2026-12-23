"""Test scripts/ops/wipe_demo_data.py (không gọi mạng thật, không đụng data/ thật)."""

import importlib.util
import sys
import urllib.error
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "ops" / "wipe_demo_data.py"


def _load():
    spec = importlib.util.spec_from_file_location("wipe_demo_data", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["wipe_demo_data"] = module
    spec.loader.exec_module(module)
    return module


w = _load()
TOKEN = "secret-token-xyz"


def test_clean_live_tmp_xoa_file_va_thu_muc_giu_gitkeep(tmp_path):
    (tmp_path / ".gitkeep").write_text("")
    (tmp_path / "a.jpg").write_bytes(b"x")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.jpg").write_bytes(b"x")

    assert w.clean_live_tmp(tmp_path) == 2
    assert {p.name for p in tmp_path.iterdir()} == {".gitkeep"}


def test_clean_live_tmp_chay_lai_an_toan(tmp_path):
    (tmp_path / "a.jpg").write_bytes(b"x")
    assert w.clean_live_tmp(tmp_path) == 1
    assert w.clean_live_tmp(tmp_path) == 0


def test_clean_live_tmp_thu_muc_khong_ton_tai(tmp_path):
    assert w.clean_live_tmp(tmp_path / "khong_co") == 0


def test_main_thieu_token_tra_2(monkeypatch):
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    assert w.main() == 2

def test_main_token_ky_tu_an_tra_2(monkeypatch, capsys):
    monkeypatch.setenv("ADMIN_TOKEN", "abc\u200bdef")
    called = []
    monkeypatch.setattr(w, "wipe_via_api", lambda base_url, token: called.append(1))

    assert w.main() == 2
    assert called == []
    assert "abc" not in capsys.readouterr().out

def test_main_api_loi_tra_1(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", TOKEN)
    monkeypatch.setattr(w, "wipe_via_api", lambda base_url, token: None)
    monkeypatch.setattr(w, "clean_live_tmp", lambda folder=None: 0)
    assert w.main() == 1


def test_main_thanh_cong_khong_in_token(monkeypatch, capsys):
    monkeypatch.setenv("ADMIN_TOKEN", TOKEN)
    report = {"sessions_cleared": 3, "log_entries_cleared": 5}
    monkeypatch.setattr(w, "wipe_via_api", lambda base_url, token: report)
    monkeypatch.setattr(w, "clean_live_tmp", lambda folder=None: 2)

    assert w.main() == 0
    out = capsys.readouterr().out
    assert "Phiên đã xóa: 3" in out
    assert "Dòng nhật ký đã xóa: 5" in out
    assert TOKEN not in out


def test_wipe_via_api_loi_ket_noi_tra_none(monkeypatch):
    def boom(*args, **kwargs):
        raise urllib.error.URLError("down")

    monkeypatch.setattr(w.urllib.request, "urlopen", boom)
    assert w.wipe_via_api("http://127.0.0.1:1", TOKEN) is None


def test_wipe_via_api_bi_tu_choi_tra_none(monkeypatch):
    def deny(*args, **kwargs):
        raise urllib.error.HTTPError("http://x", 401, "no", {}, None)

    monkeypatch.setattr(w.urllib.request, "urlopen", deny)
    assert w.wipe_via_api("http://127.0.0.1:1", TOKEN) is None