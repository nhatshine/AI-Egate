"""Dữ liệu mẫu GIẢ trong RAM, dùng khi dev/test trước khi có PostgreSQL của Thành.

Tên và số định danh đều là dữ liệu giả, không phải người thật."""
from datetime import datetime, timedelta

from app.core.security import hash_id_number
from app.db.repositories.identity_repo import IdentityRecord
from app.services.rule_engine import TicketInfo

# Giờ giả lập (giờ Việt Nam, không múi giờ), cùng quy ước với DEMO_NOW trong cấu hình.
DEMO_NOW = datetime(2026, 12, 1, 9, 0, 0)

# (mã vé, mã định danh, tên, số định danh, trạng thái vé, giờ bay so với DEMO_NOW,
#  trạng thái chuyến bay)
# TK0001: vé hợp lệ (TC01, TC02, TC03, TC05, TC07)
# TK0002: người thứ hai, dùng làm "người khác" (TC02, TC05)
# TK0003: chuyến bay còn rất lâu, chưa đến giờ làm thủ tục (TC06)
# TK0004: chuyến bay đã cất cánh (TC06)
# TK0005: vé đã bị hủy
# TK0006: vé CONFIRMED nhưng chuyến bay bị hủy (giống VN210 trong dữ liệu của Thành)
# TC04 dùng mã vé không tồn tại, ví dụ TK9999.
_PEOPLE = [
    ("TK0001", "MID000001", "NGUYEN VAN AN", "001099000001",
     "CONFIRMED", timedelta(hours=3), "ON_TIME"),
    ("TK0002", "MID000002", "TRAN THI BINH", "001099000002",
     "CONFIRMED", timedelta(hours=3), "ON_TIME"),
    ("TK0003", "MID000003", "LE VAN CUONG", "001099000003",
     "CONFIRMED", timedelta(days=5), "ON_TIME"),
    ("TK0004", "MID000004", "PHAM THI DUNG", "001099000004",
     "CONFIRMED", timedelta(hours=-2), "ON_TIME"),
    ("TK0005", "MID000005", "HOANG VAN EM", "001099000005",
     "CANCELLED", timedelta(hours=3), "ON_TIME"),
    ("TK0006", "MID000006", "DO THI GIANG", "001099000006",
     "CONFIRMED", timedelta(hours=3), "CANCELLED"),
]


def build_demo_data(pepper: str) -> tuple[list[TicketInfo], list[IdentityRecord]]:
    tickets: list[TicketInfo] = []
    identities: list[IdentityRecord] = []
    for ticket_id, identity_id, name, id_number, status, offset, flight_status in _PEOPLE:
        id_hash = hash_id_number(id_number, pepper)
        tickets.append(
            TicketInfo(
                ticket_id=ticket_id,
                passenger_name=name,
                id_number_hash=id_hash,
                booking_status=status,
                departure_time=DEMO_NOW + offset,
                flight_status=flight_status,
            )
        )
        identities.append(
            IdentityRecord(
                mock_identity_id=identity_id,
                name=name,
                id_number_hash=id_hash,
                face_ref=f"data/faces/{identity_id}.npy",
            )
        )
    return tickets, identities