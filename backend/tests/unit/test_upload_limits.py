import pytest
from app.core.errors import AppError
from app.services.image_input import read_frames_limited, read_limited


class FakeUpload:
    def __init__(self, size: int) -> None:
        self.left = size
        self.read_bytes = 0

    async def read(self, n: int = -1) -> bytes:
        take = min(n, self.left)
        self.left -= take
        self.read_bytes += take
        return b"x" * take


@pytest.mark.anyio
async def test_oversize_stops_early() -> None:
    up = FakeUpload(10_000_000)
    with pytest.raises(AppError) as exc:
        await read_limited(up, max_bytes=1000, chunk_size=500)
    assert exc.value.status_code == 413
    assert up.read_bytes <= 1500  # dừng sớm, không đọc hết 10 MB


@pytest.mark.anyio
async def test_within_limit_ok() -> None:
    assert len(await read_limited(FakeUpload(900), max_bytes=1000)) == 900


@pytest.mark.anyio
async def test_too_many_frames_not_read() -> None:
    ups = [FakeUpload(10) for _ in range(4)]
    with pytest.raises(AppError) as exc:
        await read_frames_limited(ups, max_frames=3)
    assert exc.value.status_code == 422
    assert all(u.read_bytes == 0 for u in ups)


@pytest.mark.anyio
async def test_total_limit_stops_midway() -> None:
    ups = [FakeUpload(600) for _ in range(5)]
    with pytest.raises(AppError) as exc:
        await read_frames_limited(ups, max_each=1000, max_total=1500)
    assert exc.value.status_code == 413
    assert ups[3].read_bytes == 0 and ups[4].read_bytes == 0


@pytest.mark.anyio
async def test_no_frames_is_422() -> None:
    with pytest.raises(AppError) as exc:
        await read_frames_limited([])
    assert exc.value.status_code == 422


def test_content_length_header_rejected() -> None:
    from app.main import app
    from fastapi.testclient import TestClient

    res = TestClient(app).post(
        "/api/v1/sessions", headers={"Content-Length": str(100 * 1024 * 1024)}
    )
    assert res.status_code == 413