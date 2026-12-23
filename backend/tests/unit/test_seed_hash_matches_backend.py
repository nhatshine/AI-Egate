import importlib.util
from pathlib import Path

import pytest
from app.core.security import hash_id_number
from app.services.id_normalizer import normalize_id

pytest.importorskip("pandas")
pytest.importorskip("psycopg2")
pytest.importorskip("dotenv")

SEED = Path(__file__).resolve().parents[3] / "scripts" / "db" / "seed_mock_data.py"
PEPPER = "pepper-thu-nghiem-123456"


@pytest.fixture
def seed(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("HMAC_PEPPER", PEPPER)
    monkeypatch.setenv("DATABASE_URL", "postgresql://x:y@localhost/none")
    spec = importlib.util.spec_from_file_location("seed_mock_data_under_test", SEED)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("raw", ["012345678901", "'012345678901", "001099000001"])
def test_seed_hash_equals_backend_hash(seed, raw: str) -> None:
    normalized = normalize_id(raw.lstrip("'"))
    assert normalized is not None
    assert seed.hash_id_number(raw, PEPPER) == hash_id_number(normalized, PEPPER)