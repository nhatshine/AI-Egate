import cv2
import numpy as np


def enhance_face_image(image_array: np.ndarray) -> np.ndarray:
    """
    Cân bằng sáng và độ tương phản cho ảnh khuôn mặt.
    Sử dụng CLAHE trên hệ màu LAB để giữ nguyên màu sắc (màu da).
    """
    try:
        # Chuyển đổi sang hệ màu LAB
        lab = cv2.cvtColor(image_array, cv2.COLOR_BGR2LAB)
        l_channel, a_channel, b_channel = cv2.split(lab)

        # Áp dụng CLAHE lên kênh L (Lightness)
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        cl = clahe.apply(l_channel)

        # Gộp lại và chuyển về BGR
        merged = cv2.merge((cl, a_channel, b_channel))
        enhanced_bgr = cv2.cvtColor(merged, cv2.COLOR_LAB2BGR)

        return enhanced_bgr
    except Exception:  # noqa: BLE001
        # Nếu có lỗi (ảnh rác), trả về ảnh gốc để không làm đứt luồng
        return image_array
