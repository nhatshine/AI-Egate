import cv2
import numpy as np


def enhance_qr_image(image_array: np.ndarray) -> np.ndarray:
    """
    Tiền xử lý ảnh QR: Chuyển xám, cân bằng sáng (CLAHE) và làm mờ nhẹ.
    KHÔNG dùng adaptiveThreshold vì sẽ xóa quiet zone của QR khiến pyzbar không đọc được.
    """
    # Nếu ảnh đã là grayscale
    if len(image_array.shape) == 2:
        gray = image_array
    else:
        gray = cv2.cvtColor(image_array, cv2.COLOR_BGR2GRAY)

    # Cân bằng độ tương phản cục bộ (CLAHE)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    enhanced = clahe.apply(gray)

    # Làm mờ rất nhẹ (kernel 3x3) chỉ để khử nhiễu hột
    blurred = cv2.GaussianBlur(enhanced, (3, 3), 0)

    return blurred


def get_qr_candidates(image_array: np.ndarray) -> list:
    """
    Trả về danh sách các phiên bản ảnh để thử decode lần lượt.
    Pipeline sẽ dừng ở phiên bản đầu tiên decode thành công.
    Thứ tự: từ ít can thiệp → nhiều can thiệp.
    """
    candidates = []

    # 1. Ảnh gốc (luôn thử đầu tiên — nhiều ảnh sạch chỉ cần cái này)
    candidates.append(image_array)

    # 2. Ảnh grayscale
    if len(image_array.shape) == 3:
        gray = cv2.cvtColor(image_array, cv2.COLOR_BGR2GRAY)
    else:
        gray = image_array
    candidates.append(gray)

    # 3. Ảnh CLAHE + blur nhẹ (dùng cho ảnh thiếu sáng / chói)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    enhanced = clahe.apply(gray)
    blurred = cv2.GaussianBlur(enhanced, (3, 3), 0)
    candidates.append(blurred)

    # 4. Otsu threshold (dự phòng cho ảnh tương phản kém)
    #    Otsu giữ quiet zone tốt hơn adaptiveThreshold rất nhiều
    _, otsu = cv2.threshold(blurred, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    candidates.append(otsu)

    return candidates
