"""Kết nối PostgreSQL (psycopg v3). Mỗi lần dùng mở một kết nối ngắn, đóng ngay."""
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import psycopg

from app.core.enums import ErrorCode
from app.core.errors import AppError


def to_psycopg_url(database_url: str) -> str:
    """postgresql+psycopg://... (kiểu SQLAlchemy) -> postgresql://... (psycopg hiểu)."""
    return database_url.replace("+psycopg", "", 1)


@contextmanager
def connect(database_url: str) -> Iterator[psycopg.Connection[Any]]:
    try:
        conn = psycopg.connect(to_psycopg_url(database_url), connect_timeout=3)
    except psycopg.Error as exc:
        # Cố ý không kèm chi tiết (có thể chứa host/user).
        raise AppError(ErrorCode.INTERNAL_ERROR, "Không kết nối được cơ sở dữ liệu", 503) from exc
    try:
        with conn:
            yield conn
    except psycopg.Error as exc:
        raise AppError(ErrorCode.INTERNAL_ERROR, "Lỗi truy vấn cơ sở dữ liệu", 503) from exc
    finally:
        conn.close()