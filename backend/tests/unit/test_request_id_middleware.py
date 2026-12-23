import pytest
from app.core.logging import request_id_var
from app.middleware.request_id import RequestIdMiddleware
from fastapi import FastAPI
from fastapi.testclient import TestClient


def _client() -> TestClient:
    app = FastAPI()
    app.add_middleware(RequestIdMiddleware)

    @app.get("/ping")
    def ping() -> dict[str, str]:
        return {"request_id": request_id_var.get()}

    return TestClient(app)


def test_generates_id_when_missing() -> None:
    res = _client().get("/ping")
    assert len(res.headers["x-request-id"]) == 32


@pytest.mark.parametrize("incoming", ["abc-12345678", "012345678901", "SYNTHETIC_SECRET_MARKER"])
def test_replaces_even_syntactically_safe_incoming_id(incoming) -> None:
    from uuid import UUID

    client = _client()
    res = client.get("/ping", headers={"X-Request-ID": incoming})
    assert res.headers["x-request-id"] != incoming
    assert UUID(res.headers["x-request-id"]).version == 4
    assert client.get("/ping", headers={"X-Request-ID": incoming}).headers["x-request-id"] != (
        res.headers["x-request-id"]
    )


def test_replaces_unsafe_incoming_id() -> None:
    bad = "co khoang trang va ky tu la !!"
    res = _client().get("/ping", headers={"X-Request-ID": bad})
    assert res.headers["x-request-id"] != bad
    assert len(res.headers["x-request-id"]) == 32


def test_id_is_visible_to_code_during_request() -> None:
    res = _client().get("/ping")
    assert res.json()["request_id"] == res.headers["x-request-id"]
