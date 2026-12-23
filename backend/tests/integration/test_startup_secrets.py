import pytest
from app.core.config import get_settings
from app.main import create_app


@pytest.fixture
def clean_settings():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_create_app_refuses_default_secrets_outside_dev(monkeypatch, clean_settings):
    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.setenv("HMAC_PEPPER", "dev-only-change-me")
    monkeypatch.setenv("ADMIN_TOKEN", "dev-admin-token")
    with pytest.raises(RuntimeError):
        create_app()


def test_create_app_starts_with_strong_secrets_outside_dev(monkeypatch, clean_settings):
    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.setenv("HMAC_PEPPER", "p" * 32)
    monkeypatch.setenv("ADMIN_TOKEN", "t" * 32)
    assert create_app() is not None