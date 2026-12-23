import pytest
from app.core.config import get_settings
from app.main import app
from fastapi.testclient import TestClient

client = TestClient(app)


@pytest.fixture
def prod_env(monkeypatch):
    """Giả lập chạy ở môi trường không phải dev."""
    monkeypatch.setenv("APP_ENV", "prod")
    get_settings.cache_clear()
    yield
    monkeypatch.undo()
    get_settings.cache_clear()


def test_finalize_mock_works_in_dev():
    sid = client.post("/api/v1/sessions").json()["session_id"]
    assert client.post(f"/api/v1/sessions/{sid}/finalize").status_code == 200


def test_finalize_mock_is_hidden_outside_dev(prod_env):
    sid = client.post("/api/v1/sessions").json()["session_id"]
    assert client.post(f"/api/v1/sessions/{sid}/finalize").status_code == 404