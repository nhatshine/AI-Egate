import cv2
import numpy as np

from .face.matcher import verify_match
from .face.provenance import ReferenceArtifact, runtime_contract, validate_reference
from .face.shared import extract_face_embedding
from .qr.decoder import decode_qr
from .qr.parser import parse_qr_data
from .qr.preprocess import get_qr_candidates


def _fallback_cv2_qr(image: np.ndarray) -> str | None:
    """Fallback giải mã QR bằng OpenCV QRCodeDetector."""
    try:
        detector = cv2.QRCodeDetector()
        data, _, _ = detector.detectAndDecode(image)
        if data:
            return data
    except Exception:  # noqa: BLE001, S110
        pass
    return None


def decode_qr_text(image_array: np.ndarray) -> str:
    """Đọc ảnh và giải mã ra chuỗi QR thô (giữ nguyên các bước thử nhiều phiên bản ảnh
    và fallback cv2). Backend sẽ tự tách trường và băm số định danh.

    Raises:
        LookupError: "QR_UNREADABLE" nếu không đọc được mã QR.
    """
    if image_array is None or image_array.size == 0:
        raise LookupError("QR_UNREADABLE")

    candidates = get_qr_candidates(image_array)
    for candidate in candidates:
        try:
            raw_text = decode_qr(candidate)
            if raw_text:
                return raw_text
        except ValueError:
            # pyzbar ném ValueError nếu không thấy QR, ta bắt lấy và bỏ qua để thử cv2 fallback
            pass

        fallback_text = _fallback_cv2_qr(candidate)
        if fallback_text:
            return fallback_text

    raise LookupError("QR_UNREADABLE")


def process_qr_pipeline(image_array: np.ndarray, pepper: str | None = None) -> dict:
    """Luồng xử lý QR trả về cấu trúc có error_code chuẩn (dùng cho nội bộ/eval)."""
    try:
        raw_text = decode_qr_text(image_array)
        parsed_info = parse_qr_data(raw_text, pepper=pepper)
        return {
            "status": "ok",
            # Đã bỏ raw_text và raw_fields để tránh log PII
            "data": parsed_info,
        }
    except LookupError:
        return {
            "status": "error",
            "error_code": "QR_UNREADABLE",
            "message": "Không thể nhận diện mã QR, vui lòng quét lại.",
        }
    except ValueError:
        return {
            "status": "error",
            "error_code": "QR_INVALID_FORMAT",
            "message": "Định dạng dữ liệu mã QR không hợp lệ.",
        }
    except Exception:  # noqa: BLE001
        return {
            "status": "error",
            "error_code": "MODEL_ERROR",
            "message": "Lỗi hệ thống khi xử lý mã QR.",
        }


def verify_face_pipeline(
    live_image: np.ndarray,
    reference_embedding: ReferenceArtifact,
) -> dict:
    """Luồng xác thực khuôn mặt:
    - Nhận ảnh chụp trực tiếp và artifact tham chiếu có metadata từ Backend.
    - Không tự đọc file .npy để tránh lỗ hổng Path Traversal.
    - Chỉ trả về điểm similarity (cao = giống), không tự quyết định PASS/FAIL.
    """
    if live_image is None or live_image.size == 0:
        return {
            "status": "error",
            "error_code": "FACE_NOT_DETECTED",
            "message": "Ảnh đầu vào không hợp lệ.",
        }

    try:
        contract = runtime_contract()
        reference = validate_reference(reference_embedding, contract)
        live_embedding = extract_face_embedding(live_image)
        if runtime_contract() != contract:
            raise ValueError("Runtime/model thay đổi trước so khớp")
        return verify_match(live_embedding, reference)
    except LookupError as le:
        code = str(le)
        msg = (
            "Phát hiện nhiều khuôn mặt trong khung hình."
            if code == "MULTIPLE_FACES"
            else "Không tìm thấy khuôn mặt trong khung hình."
        )
        return {
            "status": "error",
            "error_code": code,
            "message": msg,
        }
    except Exception:  # noqa: BLE001
        return {
            "status": "error",
            "error_code": "MODEL_ERROR",
            "message": "Lỗi hệ thống trong quá trình trích xuất khuôn mặt.",
        }
