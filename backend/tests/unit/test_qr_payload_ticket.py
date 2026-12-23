import pytest
from app.core.errors import AppError
from app.services.qr_payload import parse_ticket_qr

GOOD = "TICKET|TK000001|VN201|12A|NGUYEN VAN A|012345678901"


def test_returns_only_ticket_id() -> None:
    assert parse_ticket_qr(GOOD) == "TK000001"


@pytest.mark.parametrize(
    "text",
    [
        "TICKET|TK000001|VN201|12A|NGUYEN VAN A",  # thiếu trường
        "TICKET|TK000001|VN201|12A|A|012345678901|thua",  # thừa trường
        "CCCD|MI01|012345678901|NGUYEN VAN A|2000-01-01|M",  # sai loại
        "TICKET||VN201|12A|A|012345678901",  # ticket_id rỗng
        "TICKET|" + "x" * 600,  # quá dài
    ],
)
def test_bad_qr_is_unreadable(text: str) -> None:
    with pytest.raises(AppError) as exc:
        parse_ticket_qr(text)
    assert exc.value.status_code == 422
    assert "012345678901" not in exc.value.message