import numpy as np
from pyzbar.pyzbar import decode


def decode_qr(processed_image: np.ndarray) -> str:
    """
    Giải mã ảnh QR đã qua tiền xử lý thành chuỗi văn bản.
    """
    decoded_objects = decode(processed_image)

    if not decoded_objects:
        raise ValueError("Không tìm thấy hoặc không thể giải mã mã QR trong khung hình.")

    # Trích xuất dữ liệu chuỗi từ mã QR đầu tiên tìm thấy
    # Pyzbar trả về kiểu bytes nên cần decode utf-8
    qr_text = decoded_objects[0].data.decode("utf-8")
    return qr_text
