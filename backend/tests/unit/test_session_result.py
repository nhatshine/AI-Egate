from collections.abc import Iterator

import pytest
from app.core.enums import ErrorCode, Result
from app.core.errors import AppError
from app.services import session as session_service


@pytest.fixture(autouse=True)
def _clean_sessions() -> Iterator[None]:
    session_service.clear_all_sessions()
    yield
    session_service.clear_all_sessions()


def test_get_result_before_done_raises_invalid_state() -> None:
    rec = session_service.create_session()
    with pytest.raises(AppError) as exc:
        session_service.get_result(rec.session_id)
    assert exc.value.code is ErrorCode.INVALID_STATE
    assert exc.value.status_code == 409


def test_get_result_returns_stored_result() -> None:
    rec = session_service.create_session()
    final = session_service.finalize_mock(rec.session_id, None)
    assert final.result is Result.PASS
    assert session_service.get_result(rec.session_id) == final