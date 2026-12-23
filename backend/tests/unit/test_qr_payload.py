import pytest
from app.core.enums import ErrorCode
from app.core.errors import AppError
from app.services.qr_payload import IdentityQr, parse_identity_qr

VALID = "CCCD|MID000001|001099000001|NGUYEN VAN AN|01011999|M"


def _error(text: str) -> AppError:
    with pytest.raises(AppError) as exc:
        parse_identity_qr(text)
    return exc.value


def test_valid_identity_qr_is_parsed_and_keeps_leading_zero():
    assert parse_identity_qr(VALID) == IdentityQr(
        mock_identity_id="MID000001", id_number="001099000001", name="NGUYEN VAN AN"
    )


def test_spaces_and_newline_around_fields_are_stripped():
    qr = parse_identity_qr(" CCCD | MID000001 | 001099000001 | NGUYEN VAN AN |01011999|M\n")
    assert qr.id_number == "001099000001" and qr.name == "NGUYEN VAN AN"


def test_ticket_qr_is_rejected_at_identity_step():
    err = _error("TICKET|TK0001|VN123|12A|NGUYEN VAN AN|001099000001")
    assert err.code is ErrorCode.QR_UNREADABLE and err.status_code == 422


@pytest.mark.parametrize(
    "text",
    [
        "",
        "abc",
        "CCCD|MID000001|001099000001|NGUYEN VAN AN|01011999",  # thiếu trường
        VALID + "|extra",  # thừa trường
        "CCCD||001099000001|NGUYEN VAN AN|01011999|M",  # thiếu mã định danh
        "CCCD|MID000001||NGUYEN VAN AN|01011999|M",  # thiếu số định danh
        "CCCD|MID000001|001099000001||01011999|M",  # thiếu họ tên
        "CCCD|" + "A" * 600 + "|001099000001|NGUYEN VAN AN|01011999|M",  # quá dài
    ],
)
def test_malformed_qr_is_unreadable_422(text):
    err = _error(text)
    assert err.code is ErrorCode.QR_UNREADABLE and err.status_code == 422


def test_error_message_never_echoes_qr_content():
    err = _error("TICKET|TK0001|VN123|12A|NGUYEN VAN AN|001099000001")
    assert "001099000001" not in err.message and "NGUYEN" not in err.message