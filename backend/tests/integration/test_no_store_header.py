from app.main import app
from fastapi.testclient import TestClient

client = TestClient(app)


def test_health_has_no_store() -> None:
    res = client.get("/api/v1/health")
    assert res.status_code == 200
    assert res.headers["cache-control"] == "no-store"


def test_unknown_session_error_has_no_store() -> None:
    res = client.get("/api/v1/sessions/khong-co")
    assert res.status_code == 404
    assert res.headers["cache-control"] == "no-store"