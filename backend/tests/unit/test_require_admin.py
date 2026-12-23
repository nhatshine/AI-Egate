import pytest
from app.api.deps import require_admin
from app.core.config import Settings
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

TOKEN = "token-admin-thu-nghiem-123"


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr("app.api.deps.get_settings", lambda: Settings(admin_token=TOKEN))
    app = FastAPI()

    @app.get("/secret", dependencies=[Depends(require_admin)])
    def secret() -> dict[str, bool]:
        return {"ok": True}

    return TestClient(app)


def test_missing_token_is_401(client: TestClient) -> None:
    assert client.get("/secret").status_code == 401


def test_empty_token_is_401(client: TestClient) -> None:
    assert client.get("/secret", headers={"X-Admin-Token": ""}).status_code == 401


def test_wrong_token_is_401(client: TestClient) -> None:
    assert client.get("/secret", headers={"X-Admin-Token": "sai-token"}).status_code == 401


def test_correct_token_is_200(client: TestClient) -> None:
    res = client.get("/secret", headers={"X-Admin-Token": TOKEN})
    assert res.status_code == 200
    assert res.json() == {"ok": True}


def test_error_body_does_not_leak_token(client: TestClient) -> None:
    res = client.get("/secret", headers={"X-Admin-Token": "sai-token"})
    assert TOKEN not in res.text
    assert "sai-token" not in res.text