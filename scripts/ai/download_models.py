"""Script tải trước trọng số ArcFace phục vụ chạy Kiosk 100% offline."""

from deepface import DeepFace


def main() -> None:
    print("Đang tải và khởi tạo trọng số ArcFace...")
    DeepFace.build_model("ArcFace")
    print("Hoàn tất! Trọng số đã được lưu vào bộ nhớ đệm cục bộ (~/.deepface/weights/).")


if __name__ == "__main__":
    main()