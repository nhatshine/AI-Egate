import hashlib
import hmac
import os
import random
import time

import pandas as pd
import psycopg2
from dotenv import load_dotenv
from psycopg2.extras import execute_values

load_dotenv()
random.seed(42)

SECRET_PEPPER = os.getenv("HMAC_PEPPER")
RAW_DATABASE_URL = os.getenv("DATABASE_URL")

if not SECRET_PEPPER:
    raise ValueError("Chưa cấu hình HMAC_PEPPER trong file .env!")
if not RAW_DATABASE_URL:
    raise ValueError("Chưa cấu hình DATABASE_URL trong file .env!")

# Bỏ hậu tố +psycopg / +psycopg2 để psycopg2.connect() đọc được DSN từ .env chung
DATABASE_URL = RAW_DATABASE_URL.replace(
    "postgresql+psycopg2://", "postgresql://"
).replace("postgresql+psycopg://", "postgresql://")

EXCEL_PATH = "data/seed/dataset_50_tickets.xlsx"


def hash_id_number(id_num: str, pepper: str = SECRET_PEPPER) -> str:
    normalized_id = str(id_num).strip().lstrip("'")
    h = hmac.new(
        key=pepper.encode("utf-8"),
        msg=normalized_id.encode("utf-8"),
        digestmod=hashlib.sha256,
    )
    return h.hexdigest()


LAST_NAMES = [
    "NGUYEN", "TRAN", "LE", "PHAM", "HOANG",
    "VU", "VO", "DANG", "BUI", "DO", "LY", "NGO", "DUONG",
]
MIDDLE_M = [
    "VAN", "CONG", "HOANG", "MINH", "DUC", "QUOC",
    "THANH", "XUAN", "DINH", "HUU", "NGOC", "BAO",
]
FIRST_M = [
    "THANH", "ANH", "SON", "TUAN", "DUNG", "GIANG", "HAI", "KHOA",
    "LONG", "KIEN", "DAT", "HUY", "PHUC", "NAM", "NHAT", "VU",
]
MIDDLE_F = [
    "THI", "NGOC", "BAO", "PHUONG", "THU", "KHANH",
    "MY", "THANH", "HONG", "MAI", "KIM", "THUY",
]
FIRST_F = [
    "LINH", "HUONG", "TRANG", "ANH", "THAO", "HA", "VY",
    "NHUNG", "YEN", "QUYNH", "LAN", "MAI", "HIEN", "NGAN",
]


def generate_vn_name(sex):
    if sex == "M":
        return (
            f"{random.choice(LAST_NAMES)} "
            f"{random.choice(MIDDLE_M)} "
            f"{random.choice(FIRST_M)}"
        )
    return (
        f"{random.choice(LAST_NAMES)} "
        f"{random.choice(MIDDLE_F)} "
        f"{random.choice(FIRST_F)}"
    )


def scale_database(target_records=100000):
    random.seed(42)
    conn = psycopg2.connect(DATABASE_URL)
    cur = conn.cursor()

    print(f"1. Nạp dữ liệu từ file Excel {EXCEL_PATH}...")
    df_flights = pd.read_excel(EXCEL_PATH, sheet_name="flights", dtype=str)
    df_ids = pd.read_excel(EXCEL_PATH, sheet_name="mock_identities", dtype=str)
    df_tickets = pd.read_excel(EXCEL_PATH, sheet_name="tickets", dtype=str)

    cancelled_flights = df_flights[
        df_flights["status"] == "CANCELLED"
    ]["flight_id"].tolist()
    df_tickets.loc[
        df_tickets["flight_id"].isin(cancelled_flights), "booking_status"
    ] = "CANCELLED"

    df_ids["id_number"] = df_ids["id_number"].str.strip().str.lstrip("'")
    df_tickets["id_number"] = df_tickets["id_number"].str.strip().str.lstrip("'")

    df_ids["id_number_hash"] = df_ids["id_number"].apply(hash_id_number)
    df_tickets["id_number_hash"] = df_tickets["id_number"].apply(hash_id_number)

    df_ids["face_ref"] = df_ids["mock_identity_id"].apply(
        lambda x: f"data/faces/{x}.npy"
    )

    sql_flights = """
        INSERT INTO flights (flight_id, route, departure_time, gate, status)
        VALUES %s ON CONFLICT DO NOTHING;
    """
    execute_values(
        cur,
        sql_flights,
        df_flights[
            ["flight_id", "route", "departure_time", "gate", "status"]
        ].values.tolist(),
    )

    sql_ids = """
        INSERT INTO mock_identities (
            mock_identity_id, name, dob, sex, id_number_hash, face_ref
        ) VALUES %s ON CONFLICT DO NOTHING;
    """
    execute_values(
        cur,
        sql_ids,
        df_ids[
            ["mock_identity_id", "name", "dob", "sex", "id_number_hash", "face_ref"]
        ].values.tolist(),
    )

    sql_tickets = """
        INSERT INTO tickets (
            ticket_id, passenger_name, id_number_hash, flight_id, seat, booking_status
        ) VALUES %s ON CONFLICT DO NOTHING;
    """
    execute_values(
        cur,
        sql_tickets,
        df_tickets[
            [
                "ticket_id",
                "passenger_name",
                "id_number_hash",
                "flight_id",
                "seat",
                "booking_status",
            ]
        ].values.tolist(),
    )

    print("2. Bắt đầu sinh mở rộng quy mô lên 100,000 bản ghi (seed=42)...")
    t0 = time.time()

    flights_list = df_flights["flight_id"].tolist()
    batch_size = 10000

    for start_idx in range(51, target_records + 1, batch_size):
        end_idx = min(start_idx + batch_size - 1, target_records)
        ids_batch, tickets_batch = [], []

        for i in range(start_idx, end_idx + 1):
            sex = random.choice(["M", "F"])
            name = generate_vn_name(sex)
            id_num = f"0012{str(random.randint(0, 99)).zfill(2)}{str(i).zfill(6)}"
            id_hash = hash_id_number(id_num)
            seat = f"{random.randint(1, 40)}{random.choice(['A', 'B', 'C', 'D', 'E', 'F'])}"
            face_ref = f"data/faces/MID{i:06d}.npy"

            ids_batch.append(
                (f"MID{i:06d}", name, "2000-01-01", sex, id_hash, face_ref)
            )
            tickets_batch.append(
                (
                    f"TK{i:06d}",
                    name,
                    id_hash,
                    random.choice(flights_list),
                    seat,
                    "CONFIRMED",
                )
            )

        execute_values(cur, sql_ids, ids_batch)
        execute_values(cur, sql_tickets, tickets_batch)

        conn.commit()
        print(f" -> Đã nạp xong {end_idx:,}/{target_records:,} bản ghi...")

    print(f"Hoàn tất! Thời gian chạy mô phỏng tải: {time.time() - t0:.2f} giây.")
    cur.close()
    conn.close()


if __name__ == "__main__":
    scale_database()