import hashlib
import hmac


def parse_qr_data(raw_text: str, pepper: str | None = None) -> dict:
    """Phân tách chuỗi QR (dùng cho nội bộ script eval_qr.py).
    Backend thực tế sẽ tự đảm nhận việc tách trường và băm HMAC.
    """
    if not raw_text or not raw_text.strip():
        raise ValueError("Dữ liệu QR trống.")

    parts = [p.strip() for p in raw_text.strip().split("|")]

    if len(parts) != 6:
        raise ValueError("Định dạng QR không hợp lệ. Yêu cầu đúng 6 trường dữ liệu.")

    qr_type = parts[0]

    # Xác định đúng index của id_number
    if qr_type == "TICKET":
        raw_id = parts[5]
    elif qr_type == "CCCD":
        raw_id = parts[2]
    else:
        raise ValueError("Không tìm thấy loại định dạng hợp lệ (TICKET/CCCD) trong QR.")

    if not raw_id:
        raise ValueError("Không tìm thấy số định danh hợp lệ trong QR.")

    result = {
        "type": qr_type,
        "masked_id": f"****{raw_id[-4:]}" if len(raw_id) >= 4 else "****",
    }

    if pepper:
        result["id_hash"] = hmac.new(
            pepper.encode("utf-8"),
            raw_id.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

    return result
