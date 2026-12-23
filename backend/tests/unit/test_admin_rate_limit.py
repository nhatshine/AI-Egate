from app.main import app
from app.middleware.rate_limit import get_admin_limiter
from fastapi.testclient import TestClient

client = TestClient(app)
BAD = {"X-Admin-Token": "sai-token"}


def test_admin_is_limited_and_429_keeps_security_headers() -> None:
    limit = get_admin_limiter().limit
    for _ in range(limit):
        assert client.get("/api/v1/admin/sessions", headers=BAD).status_code == 401
    res = client.get("/api/v1/admin/sessions", headers=BAD)
    assert res.status_code == 429
    assert int(res.headers["retry-after"]) >= 1
    assert res.headers["cache-control"] == "no-store"
    assert len(res.headers["x-request-id"]) >= 8


def test_kiosk_endpoints_are_not_limited() -> None:
    limit = get_admin_limiter().limit
    for _ in range(limit + 10):
        assert client.get("/api/v1/health").status_code == 200