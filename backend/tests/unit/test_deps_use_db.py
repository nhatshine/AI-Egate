import pytest
from app.api import deps
from app.core.config import Settings
from app.db.repositories.pg_repos import PgSessionLogRepository, PgTicketRepository

SECRETS = {"hmac_pepper": "p" * 20, "admin_token": "a" * 20}


@pytest.mark.parametrize("env", ["dev", "prod"])
def test_use_db_selects_postgres_repositories(
    monkeypatch: pytest.MonkeyPatch, env: str
) -> None:
    settings = Settings(use_db=True, app_env=env, **SECRETS)
    monkeypatch.setattr("app.api.deps.get_settings", lambda: settings)
    monkeypatch.setattr("app.api.deps._service", None)
    service = deps.get_verification_service()
    assert isinstance(service.logs, PgSessionLogRepository)
    assert isinstance(service._tickets, PgTicketRepository)