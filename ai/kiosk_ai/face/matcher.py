import numpy as np
from scipy.spatial.distance import cosine


def verify_match(live_embedding: np.ndarray, db_embedding: np.ndarray) -> dict:
    """Tính độ tương đồng Cosine (Cosine Similarity) giữa 2 vector 512 chiều.

    Chiều của điểm:
    - similarity = 1.0 - cosine_distance
    - Điểm càng CAO nghĩa là khuôn mặt càng GIỐNG nhau (đạt khi >= ngưỡng ở Backend).
    - Module AI chỉ trả về điểm số, Rule Engine ở Backend sẽ quyết định PASS/FAIL.
    """
    try:
        live_vec = np.asarray(live_embedding, dtype=np.float32).flatten()
        db_vec = np.asarray(db_embedding, dtype=np.float32).flatten()

        if live_vec.shape != (512,) or db_vec.shape != (512,):
            return {
                "status": "error",
                "error_code": "INVALID_EMBEDDING_SHAPE",
                "message": "Vector đặc trưng phải có kích thước chuẩn 512 chiều (ArcFace).",
            }

        distance = float(cosine(live_vec, db_vec))
        similarity = float(np.clip(1.0 - distance, -1.0, 1.0))

        # Kiểm tra lỗi Toán học (NaN hoặc Infinity) do vector toàn số 0
        if not np.isfinite(similarity):
            return {
                "status": "error",
                "error_code": "MODEL_ERROR",
                "message": "Lỗi tính toán độ tương đồng: kết quả NaN (có thể do vector khuôn mặt trống).",
            }

        return {
            "status": "ok",
            # Không làm tròn trước khi Rule Engine so sánh ngưỡng.
            "similarity": similarity,
        }
    except Exception:  # noqa: BLE001
        return {
            "status": "error",
            "error_code": "MODEL_ERROR",
            "message": "Lỗi tính toán độ tương đồng khuôn mặt.",
        }
