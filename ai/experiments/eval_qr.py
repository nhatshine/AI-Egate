import os
import sys
import time

import cv2

# Tắt 2 cảnh báo đỏ/vàng của TensorFlow và DeepFace cho sạch Terminal
os.environ["TF_CPP_MIN_LOG_LEVEL"] = "2"  # Tắt log TensorFlow
os.environ["TF_ENABLE_ONEDNN_OPTS"] = "0"  # Tắt cảnh báo oneDNN

# Thêm đường dẫn gốc
sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from ai.kiosk_ai.pipeline import process_qr_pipeline


def evaluate_qr_accuracy():
    # Sửa đường dẫn trỏ tới thư mục chứa ảnh vừa sinh ra
    qr_folder = "ai/experiments/test_qrs"

    if not os.path.exists(qr_folder):
        print(f"❌ Thư mục '{qr_folder}' không tồn tại. Hãy chạy script tạo ảnh trước.")
        return

    image_files = [f for f in os.listdir(qr_folder) if f.endswith((".png", ".jpg", ".jpeg"))]

    if len(image_files) == 0:
        print(f"⚠️ Thư mục '{qr_folder}' đang trống.")
        return

    total = len(image_files)
    success = 0

    print(f"🚀 BẮT ĐẦU ĐÁNH GIÁ {total} ẢNH QR...")
    print("-" * 65)

    for img_name in image_files:
        img_path = os.path.join(qr_folder, img_name)
        image_array = cv2.imread(img_path)

        if image_array is None:
            print(f"[LỖI] Không thể đọc được file: {img_name}")
            continue

        start_time = time.time()
        # Chạy luồng pipeline (không truyền pepper)
        result = process_qr_pipeline(image_array)
        latency_ms = (time.time() - start_time) * 1000

        # Check theo format mới của Backend: "ok" thay vì "success"
        if result.get("status") == "ok":
            success += 1
            # Lấy mã định danh đã che (masked_id) để in ra
            masked_id = result.get("data", {}).get("masked_id", "Unknown")
            print(f"✅ [PASS] {img_name:<20} | Trễ: {latency_ms:6.1f}ms | ID: {masked_id}")
        else:
            # Lấy error_code chuẩn hóa (QR_UNREADABLE, QR_INVALID_FORMAT...)
            err_code = result.get("error_code", "UNKNOWN_ERROR")
            err_msg = result.get("message", "Không rõ nguyên nhân")
            print(
                f"❌ [FAIL] {img_name:<20} | Trễ: {latency_ms:6.1f}ms | Lỗi: {err_code} ({err_msg})"
            )

    accuracy = (success / total) * 100
    print("-" * 65)
    print("📊 KẾT QUẢ ĐÁNH GIÁ (KPI >= 95%):")
    print(f" - Tổng ảnh test : {total}")
    print(f" - Thành công    : {success}")
    print(f" - Tỷ lệ ĐẠT     : {accuracy:.2f}%")


if __name__ == "__main__":
    evaluate_qr_accuracy()
