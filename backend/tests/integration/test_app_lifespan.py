import json
from types import SimpleNamespace

import pytest
from app.core.config import Settings
from app.core.enums import ErrorCode
from app.core.errors import AppError
from app.main import app
from app.services.vision_client import RealVisionClient
from fastapi.testclient import TestClient


def test_app_starts_and_stops_with_stub_vision(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.main.get_settings", lambda: Settings(vision_mode="stub"))
    with TestClient(app) as client:  # chạy cả lifespan khởi động và tắt
        assert client.get("/api/v1/health").status_code == 200


def _real_startup(tmp_path, monkeypatch, failure=None):
    events = []
    path = tmp_path / "thresholds.json"
    doc = {"face_verification": {"threshold": 0.4}, "liveness": {"synthetic": True}}
    if failure == "threshold":
        doc["face_verification"]["threshold"] = None
    if failure == "config":
        doc.pop("liveness")
    path.write_text(json.dumps(doc), encoding="utf-8")
    def assets():
        events.append("assets")
        if failure == "assets":
            raise FileNotFoundError("SYNTHETIC_SECRET_MARKER")
    def kit():
        events.append("kit")
        return SimpleNamespace(
            extractor=SimpleNamespace(close=lambda: events.append("extractor-close")),
            FrameSample=lambda **kwargs: SimpleNamespace(**kwargs),
            check_liveness=lambda *args: SimpleNamespace(status=SimpleNamespace(value="pass")),
        )
    def warmup():
        events.append("warmup")
        if failure == "warmup":
            vision.liveness_passed([])
            raise RuntimeError("SYNTHETIC_SECRET_MARKER")
    vision = RealVisionClient(
        thresholds_path=path, warmup_fn=warmup, kit_loader=kit,
        config_loader=lambda data: object(), model_preflight=assets,
    )
    def close():
        events.append("client-close")
        vision.close()
    monkeypatch.setattr("app.main.get_settings", lambda: Settings(vision_mode="real"))
    monkeypatch.setattr("app.main.get_vision_client", lambda: vision)
    monkeypatch.setattr("app.main.close_vision_client", close)
    return events


@pytest.mark.parametrize("failure", ["threshold", "config", "assets", "warmup"])
def test_real_startup_failure_never_serves_and_always_closes(
    tmp_path, monkeypatch, capsys, failure
):
    events = _real_startup(tmp_path, monkeypatch, failure)
    with pytest.raises((AppError, RuntimeError)) as exc, TestClient(app):
        events.append("serving")
    assert "serving" not in events
    assert events.count("client-close") == 1
    if failure != "warmup":
        assert isinstance(exc.value, AppError)
        assert (exc.value.code, exc.value.status_code) == (ErrorCode.INTERNAL_ERROR, 503)
        assert "warmup" not in events
        assert "kit" not in events
    else:
        assert events.count("extractor-close") == 1
    captured = capsys.readouterr()
    assert "SYNTHETIC_SECRET_MARKER" not in captured.out + captured.err


def test_valid_real_startup_preflights_then_warms_once_and_closes(tmp_path, monkeypatch):
    events = _real_startup(tmp_path, monkeypatch)
    with TestClient(app) as client:
        assert client.get("/api/v1/health").status_code == 200
        assert events == ["assets", "warmup"]
    assert events == ["assets", "warmup", "client-close"]


def test_stub_startup_never_constructs_real_client_or_reads_assets(monkeypatch):
    monkeypatch.setattr("app.main.get_settings", lambda: Settings(vision_mode="stub"))
    monkeypatch.setattr("app.main.get_vision_client",
                        lambda: pytest.fail("STUB startup must not load REAL assets"))
    monkeypatch.setattr("app.main.close_vision_client", lambda: None)
    with TestClient(app) as client:
        assert client.get("/api/v1/health").status_code == 200


@pytest.mark.parametrize("missing", ["MODEL_MANIFEST", "RUNTIME_RECEIPT"])
def test_real_startup_missing_provenance_never_warms_or_serves(
    tmp_path, tmp_path_factory, monkeypatch, missing
):
    pytest.importorskip("kiosk_ai")
    from ai.tests.provenance_fixtures import configure_trust
    configure_trust(tmp_path_factory.mktemp("lifespan-trust"), monkeypatch)
    monkeypatch.delenv("EGATE_" + missing)
    path = tmp_path / "thresholds.json"
    path.write_text(json.dumps({"face_verification": {"threshold": 0.4}, "liveness": {
        "ear_threshold": 0.2, "min_consecutive_frames": 2,
        "min_blinks": 1, "min_valid_frames": 30}}), encoding="utf-8")
    events = []
    vision = RealVisionClient(thresholds_path=path, warmup_fn=lambda: events.append("warmup"))
    def close():
        events.append("close")
        vision.close()
    monkeypatch.setattr("app.main.get_settings", lambda: Settings(vision_mode="real"))
    monkeypatch.setattr("app.main.get_vision_client", lambda: vision)
    monkeypatch.setattr("app.main.close_vision_client", close)
    with pytest.raises(AppError) as exc, TestClient(app):
        events.append("serving")
    assert (exc.value.code, exc.value.status_code) == (ErrorCode.INTERNAL_ERROR, 503)
    assert events == ["close"]
