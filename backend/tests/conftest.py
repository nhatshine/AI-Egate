import os

import pytest
from app.middleware.rate_limit import get_admin_limiter


@pytest.fixture(autouse=True)
def _reset_admin_rate_limit() -> None:
    get_admin_limiter().reset()


@pytest.fixture(scope="session")
def postgres_fixture():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Không có TEST_DATABASE_URL (Postgres fixture)")
    from backend.tests.fixtures.postgres import prepare

    return prepare(url)
