import pytest
from app.main import app
from fastapi.testclient import TestClient

client = TestClient(app)
HTTP_METHODS = {"get", "post", "put", "patch", "delete"}


def _admin_routes() -> list[tuple[str, str]]:
    # Lấy từ OpenAPI vì đã gộp đủ tiền tố của router con.
    return [
        (method.upper(), path)
        for path, item in app.openapi()["paths"].items()
        if "/admin" in path
        for method in item
        if method in HTTP_METHODS
    ]


def test_admin_routes_exist() -> None:
    # Chống "pass rỗng" nếu ai đó đổi tiền tố đường dẫn.
    assert len(_admin_routes()) >= 3


@pytest.mark.parametrize(("method", "path"), _admin_routes())
def test_admin_route_rejects_missing_token(method: str, path: str) -> None:
    assert client.request(method, path).status_code == 401


@pytest.mark.parametrize(("method", "path"), _admin_routes())
def test_admin_route_rejects_wrong_token(method: str, path: str) -> None:
    res = client.request(method, path, headers={"X-Admin-Token": "sai-token"})
    assert res.status_code == 401


def test_kiosk_routes_do_not_require_admin_token() -> None:
    assert client.get("/api/v1/health").status_code == 200
    assert client.post("/api/v1/sessions").status_code == 201


def test_admin_token_in_query_string_is_not_accepted() -> None:
    # Token phải qua header; URL hay bị ghi vào log và lịch sử trình duyệt.
    res = client.get("/api/v1/admin/sessions?x_admin_token=dev-admin-token")
    assert res.status_code == 401