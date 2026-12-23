from app.db.pg import to_psycopg_url


def test_strips_sqlalchemy_driver_suffix() -> None:
    assert (
        to_psycopg_url("postgresql+psycopg://u:p@localhost:5432/db")
        == "postgresql://u:p@localhost:5432/db"
    )


def test_plain_url_unchanged() -> None:
    assert to_psycopg_url("postgresql://u:p@h/db") == "postgresql://u:p@h/db"