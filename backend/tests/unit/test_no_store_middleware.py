from app.middleware.no_store import NoStoreMiddleware
from fastapi import FastAPI
from fastapi.testclient import TestClient


def _client() -> TestClient:
    app = FastAPI()
    app.add_middleware(NoStoreMiddleware)

    @app.get("/ping")
    def ping() -> dict[str, str]:
        return {"ok": "1"}

    return TestClient(app)


def test_success_response_has_no_store() -> None:
    res = _client().get("/ping")
    assert res.status_code == 200
    assert res.headers["cache-control"] == "no-store"
    assert res.headers["pragma"] == "no-cache"


def test_error_response_has_no_store() -> None:
    res = _client().get("/khong-ton-tai")
    assert res.status_code == 404
    assert res.headers["cache-control"] == "no-store"