"""Truy cập dữ liệu định danh giả (mock_identities): giao diện và bản trong RAM."""
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class IdentityRecord:
    """Một dòng mock_identities. Chỉ có hash, không có số định danh thô."""

    mock_identity_id: str
    name: str
    id_number_hash: str
    face_ref: str | None = None  # đường dẫn file embedding .npy; None nếu chưa có


class IdentityRepository(Protocol):
    def get_by_id(self, mock_identity_id: str) -> IdentityRecord | None:
        """Trả định danh theo mã (lấy từ QR định danh) hoặc None nếu không có."""
        ...


class InMemoryIdentityRepository:
    def __init__(self, identities: Iterable[IdentityRecord] = ()) -> None:
        self._by_id = {i.mock_identity_id: i for i in identities}

    def get_by_id(self, mock_identity_id: str) -> IdentityRecord | None:
        return self._by_id.get(mock_identity_id)