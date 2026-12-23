import pytest
from app.core.errors import AppError
from app.services.image_input import MAX_FRAMES, MAX_IMAGE_BYTES, decode_frames, decode_image


@pytest.mark.parametrize("data", [b"", b"x" * (MAX_IMAGE_BYTES + 1)])
def test_empty_or_oversize_is_422(data: bytes) -> None:
    with pytest.raises(AppError) as exc:
        decode_image(data)
    assert exc.value.status_code == 422


def test_frames_empty_is_422() -> None:
    with pytest.raises(AppError) as exc:
        decode_frames([])
    assert exc.value.status_code == 422


def test_frames_too_many_is_422() -> None:
    with pytest.raises(AppError) as exc:
        decode_frames([b"x"] * (MAX_FRAMES + 1))
    assert exc.value.status_code == 422


def test_frames_total_size_is_422(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.services.image_input.MAX_TOTAL_BYTES", 10)
    with pytest.raises(AppError) as exc:
        decode_frames([b"12345678", b"12345678"])
    assert exc.value.status_code == 422