"""Phân tích chuỗi văn bản đọc từ QR định danh (định dạng v1, xem ADR 0003).

QR định danh: CCCD|mock_identity_id|id_number|name|dob|sex

Module AI chỉ đọc ảnh ra chuỗi; việc tách trường và băm số định danh nằm ở backend
để chuẩn hóa và pepper chỉ có MỘT nơi duy nhất (ADR 0002).
"""
from dataclasses import dataclass

from app.core.enums import ErrorCode
from app.core.errors import AppError

_MAX_QR_TEXT_LENGTH = 512
_IDENTITY_PREFIX = "CCCD"
_IDENTITY_FIELD_COUNT = 6


@dataclass(frozen=True)
class IdentityQr:
    """Các trường backend cần từ QR định danh (ngày sinh, giới tính không dùng).

    id_number là số THÔ: chỉ giữ trong RAM, không ghi log, không lưu DB.
    """

    mock_identity_id: str
    id_number: str
    name: str


def _unreadable(message: str = "Không đọc được mã QR, vui lòng quét lại") -> AppError:
    # Cố ý KHÔNG đưa nội dung QR vào thông báo (có thể chứa số định danh).
    return AppError(ErrorCode.QR_UNREADABLE, message, 422)


def parse_identity_qr(text: str) -> IdentityQr:
    if len(text) > _MAX_QR_TEXT_LENGTH:
        raise _unreadable()
    parts = [p.strip() for p in text.strip().split("|")]
    if len(parts) != _IDENTITY_FIELD_COUNT:
        raise _unreadable()
    prefix, mock_identity_id, id_number, name, _dob, _sex = parts
    if prefix != _IDENTITY_PREFIX:
        raise _unreadable("Mã QR không phải QR định danh, vui lòng quét lại")
    if not (mock_identity_id and id_number and name):
        raise _unreadable()
    return IdentityQr(mock_identity_id=mock_identity_id, id_number=id_number, name=name)


_TICKET_PREFIX = "TICKET"
_TICKET_FIELD_COUNT = 6


def parse_ticket_qr(text: str) -> str:
    """QR vé: TICKET|ticket_id|flight_id|seat|passenger_name|id_number.

    Chỉ trả ticket_id. Các trường còn lại (gồm số định danh THÔ) bị bỏ ngay,
    không đi tiếp vào log, phản hồi hay phiên.
    """
    if len(text) > _MAX_QR_TEXT_LENGTH:
        raise _unreadable()
    parts = [p.strip() for p in text.strip().split("|")]
    if len(parts) != _TICKET_FIELD_COUNT:
        raise _unreadable()
    if parts[0] != _TICKET_PREFIX:
        raise _unreadable("Mã QR không phải QR vé, vui lòng quét lại")
    ticket_id = parts[1]
    if not ticket_id:
        raise _unreadable()
    return ticket_id