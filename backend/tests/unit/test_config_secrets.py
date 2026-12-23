import pytest
from app.core.config import Settings, ensure_safe_secrets

GOOD = "x" * 32
DEFAULT_PEPPER = "dev-only-change-me"
DEFAULT_TOKEN = "dev-admin-token"


def _settings(**kw) -> Settings:
    # _env_file=None: không đọc file .env thật khi test
    return Settings(_env_file=None, **kw)


def test_dev_allows_default_secrets():
    ensure_safe_secrets(
        _settings(app_env="dev", hmac_pepper=DEFAULT_PEPPER, admin_token=DEFAULT_TOKEN)
    )


def test_prod_rejects_default_secrets():
    s = _settings(app_env="prod", hmac_pepper=DEFAULT_PEPPER, admin_token=DEFAULT_TOKEN)
    with pytest.raises(RuntimeError) as exc:
        ensure_safe_secrets(s)
    assert "HMAC_PEPPER" in str(exc.value)
    assert "ADMIN_TOKEN" in str(exc.value)


def test_prod_rejects_placeholder_from_env_example():
    s = _settings(app_env="prod", hmac_pepper="doi-gia-tri-nay", admin_token=GOOD)
    with pytest.raises(RuntimeError) as exc:
        ensure_safe_secrets(s)
    assert "HMAC_PEPPER" in str(exc.value)
    assert "ADMIN_TOKEN" not in str(exc.value)


def test_prod_rejects_short_secret():
    s = _settings(app_env="prod", hmac_pepper="ngan", admin_token=GOOD)
    with pytest.raises(RuntimeError):
        ensure_safe_secrets(s)


def test_prod_accepts_strong_secrets():
    ensure_safe_secrets(_settings(app_env="prod", hmac_pepper=GOOD, admin_token=GOOD))