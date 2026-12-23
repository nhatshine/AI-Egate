"""Đường enrollment cũ đã bị chặn: không tạo embedding thiếu provenance.

Dùng scripts/ai/build_reference_embeddings.py --help để xem CLI thay thế.
Không tự chuyển đổi embedding cũ hoặc tự bổ sung metadata.
"""


def image_to_embedding(image_path, output_npy_path):
    raise RuntimeError(
        "Enrollment cũ bị chặn. Dùng scripts/ai/build_reference_embeddings.py "
        "để tạo mới embedding và provenance; không ghi đè dữ liệu cũ."
    )


if __name__ == "__main__":
    raise SystemExit("Đã chặn CLI cũ; dùng scripts/ai/build_reference_embeddings.py --help")
