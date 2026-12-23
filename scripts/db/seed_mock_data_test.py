import argparse
import hashlib
import hmac
import os
import random
import re
import time
from datetime import date, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import psycopg
from openpyxl import load_workbook

EXCEL_PATH = "data/seed/dataset_50_tickets.xlsx"
DEFAULT_DEMO_NOW = "2026-11-20T08:00:00+07:00"

EXPECTED_TEST_HOST = "127.0.0.1"
EXPECTED_TEST_PORT = 5433
EXPECTED_TEST_DB = "egate_test"
EXPECTED_TEST_USER = "kiosk_test"

FORBIDDEN_DB_NAMES = {"kiosk", "postgres", "airport_sim", "template0", "template1"}
FORBIDDEN_DB_USERS = {"kiosk", "postgres"}
FORBIDDEN_QUERY_PARAMS = {
    "host",
    "hostaddr",
    "port",
    "dbname",
    "database",
    "user",
    "service",
    "passfile",
    "options",
    "target_session_attrs",
}

REQUIRED_TABLES = {
    "flights",
    "mock_identities",
    "tickets",
    "verification_sessions",
}
REQUIRED_COLUMNS = {
    ("flights", "flight_id"),
    ("flights", "departure_time"),
    ("flights", "status"),
    ("mock_identities", "mock_identity_id"),
    ("mock_identities", "id_number_hash"),
    ("tickets", "ticket_id"),
    ("tickets", "passenger_name"),
    ("tickets", "id_number_hash"),
    ("tickets", "flight_id"),
    ("tickets", "booking_status"),
    ("verification_sessions", "session_id"),
    ("verification_sessions", "ticket_id"),
    ("verification_sessions", "verification_result"),
    ("verification_sessions", "fail_reason"),
    ("verification_sessions", "created_at"),
    ("verification_sessions", "qr_ticket_ms"),
    ("verification_sessions", "db_lookup_ms"),
    ("verification_sessions", "qr_identity_ms"),
    ("verification_sessions", "text_match_ms"),
    ("verification_sessions", "liveness_ms"),
    ("verification_sessions", "face_verify_ms"),
    ("verification_sessions", "total_ms"),
}
REQUIRED_INDEXED_COLUMNS = {
    ("flights", "flight_id"),
    ("flights", "departure_time"),
    ("flights", "status"),
    ("mock_identities", "mock_identity_id"),
    ("mock_identities", "id_number_hash"),
    ("tickets", "ticket_id"),
    ("tickets", "id_number_hash"),
    ("tickets", "flight_id"),
    ("verification_sessions", "session_id"),
    ("verification_sessions", "ticket_id"),
    ("verification_sessions", "verification_result"),
    ("verification_sessions", "created_at"),
}
FORBIDDEN_INDEXES = {"idx_ticket_id"}

LAST_NAMES = [
    "NGUYEN",
    "TRAN",
    "LE",
    "PHAM",
    "HOANG",
    "VU",
    "VO",
    "DANG",
    "BUI",
    "DO",
    "LY",
    "NGO",
    "DUONG",
]
MIDDLE_M = [
    "VAN",
    "CONG",
    "HOANG",
    "MINH",
    "DUC",
    "QUOC",
    "THANH",
    "XUAN",
    "DINH",
    "HUU",
    "NGOC",
    "BAO",
]
FIRST_M = [
    "THANH",
    "ANH",
    "SON",
    "TUAN",
    "DUNG",
    "GIANG",
    "HAI",
    "KHOA",
    "LONG",
    "KIEN",
    "DAT",
    "HUY",
    "PHUC",
    "NAM",
    "NHAT",
    "VU",
]
MIDDLE_F = [
    "THI",
    "NGOC",
    "BAO",
    "PHUONG",
    "THU",
    "KHANH",
    "MY",
    "THANH",
    "HONG",
    "MAI",
    "KIM",
    "THUY",
]
FIRST_F = [
    "LINH",
    "HUONG",
    "TRANG",
    "ANH",
    "THAO",
    "HA",
    "VY",
    "NHUNG",
    "YEN",
    "QUYNH",
    "LAN",
    "MAI",
    "HIEN",
    "NGAN",
]


def normalize_psycopg_dsn(raw_dsn: str) -> str:
    """Chuẩn hóa DSN cho psycopg v3 (loại bỏ hậu tố +psycopg / +psycopg2 nếu có)."""
    return raw_dsn.replace("postgresql+psycopg://", "postgresql://").replace(
        "postgresql+psycopg2://", "postgresql://"
    )


def resolve_test_dsn(explicit_dsn: str | None = None) -> str:
    """
    Chỉ lấy DSN từ tham số truyền tường minh hoặc biến môi trường TEST_DATABASE_URL.
    Bắt buộc host=127.0.0.1, port=5433, dbname=egate_test, user=kiosk_test;
    từ chối thiếu port, query params ghi đè target và tuyệt đối không fallback demo DB.
    """
    raw_dsn = (explicit_dsn or os.environ.get("TEST_DATABASE_URL", "")).strip()
    if not raw_dsn:
        raise ValueError(
            "Thiếu TEST_DATABASE_URL hoặc tham số --test-database-url. "
            "Script test không tự nạp .env và không fallback sang DATABASE_URL."
        )

    normalized = normalize_psycopg_dsn(raw_dsn)
    demo_dsn = os.environ.get("DATABASE_URL", "").strip()
    if demo_dsn and normalize_psycopg_dsn(demo_dsn) == normalized:
        raise RuntimeError("TỪ CHỐI CHẠY: TEST_DATABASE_URL đang trùng với DATABASE_URL của demo!")

    parsed = urlparse(normalized)
    if parsed.scheme not in {"postgres", "postgresql"}:
        raise ValueError(f"Scheme DSN không hợp lệ cho PostgreSQL: {parsed.scheme!r}")

    if parsed.params or parsed.fragment:
        raise RuntimeError("TỪ CHỐI CHẠY: DSN không được chứa URL params hoặc fragment.")

    query_params = parse_qs(parsed.query, keep_blank_values=True)
    forbidden_keys = sorted(k for k in query_params if k.lower() in FORBIDDEN_QUERY_PARAMS)
    if forbidden_keys:
        raise RuntimeError(
            f"TỪ CHỐI CHẠY: DSN chứa query parameter ghi đè target kết nối {forbidden_keys}."
        )

    netloc_host_part = parsed.netloc.rsplit("@", 1)[-1]
    if "," in netloc_host_part or not parsed.hostname:
        raise RuntimeError(
            "TỪ CHỐI CHẠY: DSN thiếu hostname hoặc chứa nhiều host "
            f"(bắt buộc '{EXPECTED_TEST_HOST}')."
        )

    if parsed.hostname != EXPECTED_TEST_HOST:
        raise RuntimeError(
            f"TỪ CHỐI CHẠY: Hostname '{parsed.hostname}' không hợp lệ "
            f"(bắt buộc '{EXPECTED_TEST_HOST}')."
        )

    if parsed.port is None:
        raise RuntimeError(
            f"TỪ CHỐI CHẠY: DSN thiếu port kết nối (bắt buộc port {EXPECTED_TEST_PORT})."
        )

    if parsed.port != EXPECTED_TEST_PORT:
        raise RuntimeError(
            f"TỪ CHỐI CHẠY: Cổng kết nối {parsed.port} không khớp test container "
            f"(bắt buộc cổng {EXPECTED_TEST_PORT})."
        )

    db_name = parsed.path.lstrip("/")
    db_user = parsed.username or ""

    if db_name in FORBIDDEN_DB_NAMES or db_name != EXPECTED_TEST_DB:
        raise RuntimeError(
            f"TỪ CHỐI CHẠY: Database đích '{db_name}' không khớp test DB '{EXPECTED_TEST_DB}'."
        )
    if db_user in FORBIDDEN_DB_USERS or db_user != EXPECTED_TEST_USER:
        raise RuntimeError(
            f"TỪ CHỐI CHẠY: Database user '{db_user}' không khớp test user '{EXPECTED_TEST_USER}'."
        )

    return normalized


def _extract_indexed_columns(indexdef: str) -> list[str]:
    """Trích danh sách tên cột từ câu lệnh CREATE INDEX trong pg_indexes.indexdef."""
    match = re.search(r"\(([^()]+)\)\s*(?:WHERE|$)", indexdef, flags=re.IGNORECASE)
    if not match:
        return []
    cols: list[str] = []
    for raw_col in match.group(1).split(","):
        cleaned = raw_col.strip().strip('"').split()
        if cleaned:
            cols.append(cleaned[0].strip('"'))
    return cols


def verify_test_schema(conn) -> None:
    """
    Kiểm tra bảng, đủ 7 cột latency và các index thiết yếu theo db/indexes.sql
    trên test volume trước khi ghi dữ liệu.
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = 'public';
            """
        )
        existing_tables = {row[0] for row in cur.fetchall()}
        missing_tables = REQUIRED_TABLES - existing_tables
        if missing_tables:
            raise RuntimeError(
                f"Test volume thiếu bảng {sorted(missing_tables)}. "
                "Hãy recreate test volume bằng: "
                "docker compose -f docker-compose.test.yml down -v && "
                "docker compose -f docker-compose.test.yml up -d"
            )

        cur.execute(
            """
            SELECT table_name, column_name
            FROM information_schema.columns
            WHERE table_schema = 'public';
            """
        )
        existing_cols = {(row[0], row[1]) for row in cur.fetchall()}
        missing_cols = REQUIRED_COLUMNS - existing_cols
        if missing_cols:
            raise RuntimeError(
                f"Test volume lệch schema, thiếu cột {sorted(missing_cols)}. "
                "Hãy recreate test volume để áp dụng db/schema.sql mới nhất."
            )

        cur.execute(
            """
            SELECT tablename, indexname, indexdef
            FROM pg_indexes
            WHERE schemaname = 'public';
            """
        )
        index_rows = cur.fetchall()
        existing_indexes = {row[1] for row in index_rows}
        stale_indexes = FORBIDDEN_INDEXES & existing_indexes
        if stale_indexes:
            raise RuntimeError(
                f"Test volume đang chứa index cũ {sorted(stale_indexes)}. "
                "Hãy recreate test volume để áp dụng db/indexes.sql mới nhất."
            )

        indexed_columns: set[tuple[str, str]] = set()
        for tbl_name, _idx_name, idx_def in index_rows:
            for col_name in _extract_indexed_columns(idx_def):
                indexed_columns.add((tbl_name, col_name))

        missing_indexed_cols = REQUIRED_INDEXED_COLUMNS - indexed_columns
        if missing_indexed_cols:
            raise RuntimeError(
                "Test volume thiếu index thiết yếu trên các cột "
                f"{sorted(missing_indexed_cols)} theo db/indexes.sql. "
                "Hãy recreate test volume để áp dụng db/indexes.sql."
            )


def validate_test_database(conn, verify_schema: bool = True) -> None:
    """
    Xác minh đầy đủ metadata trên connection (kể cả connection do caller truyền vào):
    bắt buộc host=127.0.0.1, port=5433, dbname=egate_test, user=kiosk_test;
    từ chối caller connection thiếu thông tin xác minh trước mọi câu lệnh ghi.
    """
    info = getattr(conn, "info", None)
    if info is None:
        raise RuntimeError(
            "TỪ CHỐI GHI DỮ LIỆU: Caller connection thiếu metadata xác minh (conn.info)."
        )

    info_host = getattr(info, "host", None)
    info_hostaddr = getattr(info, "hostaddr", None)
    info_port = getattr(info, "port", None)
    info_db = getattr(info, "dbname", None)
    info_user = getattr(info, "user", None)

    effective_host = info_host or info_hostaddr
    if not effective_host or effective_host != EXPECTED_TEST_HOST:
        raise RuntimeError(
            f"TỪ CHỐI GHI DỮ LIỆU: Connection host='{effective_host}' "
            f"không khớp '{EXPECTED_TEST_HOST}'."
        )
    if info_hostaddr and info_hostaddr != EXPECTED_TEST_HOST:
        raise RuntimeError(
            f"TỪ CHỐI GHI DỮ LIỆU: Connection hostaddr='{info_hostaddr}' "
            f"không khớp '{EXPECTED_TEST_HOST}'."
        )

    if info_port is None or not str(info_port).isdigit():
        raise RuntimeError(
            "TỪ CHỐI GHI DỮ LIỆU: Connection thiếu thông tin port xác minh "
            f"(bắt buộc {EXPECTED_TEST_PORT})."
        )
    if int(info_port) != EXPECTED_TEST_PORT:
        raise RuntimeError(
            f"TỪ CHỐI GHI DỮ LIỆU: Connection port={info_port} "
            f"không khớp test port {EXPECTED_TEST_PORT}."
        )

    if not info_db or info_db in FORBIDDEN_DB_NAMES or info_db != EXPECTED_TEST_DB:
        raise RuntimeError(
            f"TỪ CHỐI GHI DỮ LIỆU: Connection dbname='{info_db}' không khớp '{EXPECTED_TEST_DB}'."
        )

    if not info_user or info_user in FORBIDDEN_DB_USERS or info_user != EXPECTED_TEST_USER:
        raise RuntimeError(
            f"TỪ CHỐI GHI DỮ LIỆU: Connection user='{info_user}' không khớp '{EXPECTED_TEST_USER}'."
        )

    with conn.cursor() as cur:
        cur.execute("SELECT current_database(), current_user;")
        row = cur.fetchone()
        if not row or len(row) < 2:
            raise RuntimeError(
                "TỪ CHỐI GHI DỮ LIỆU: Không xác minh được current_database() / current_user."
            )
        current_db, current_usr = row[0], row[1]

    if current_db in FORBIDDEN_DB_NAMES or current_db != EXPECTED_TEST_DB:
        raise RuntimeError(
            f"TỪ CHỐI GHI DỮ LIỆU: Session đang kết nối tới DB '{current_db}' "
            f"(yêu cầu '{EXPECTED_TEST_DB}')."
        )
    if current_usr in FORBIDDEN_DB_USERS or current_usr != EXPECTED_TEST_USER:
        raise RuntimeError(
            f"TỪ CHỐI GHI DỮ LIỆU: Session đang dùng user '{current_usr}' "
            f"(yêu cầu '{EXPECTED_TEST_USER}')."
        )

    if verify_schema:
        verify_test_schema(conn)


def get_secret_pepper(pepper: str | None = None) -> str:
    resolved = (pepper or os.environ.get("HMAC_PEPPER", "")).strip()
    if not resolved:
        raise ValueError("Thiếu biến môi trường HMAC_PEPPER (hoặc tham số pepper truyền vào).")
    return resolved


def hash_id_number(id_num: str, pepper: str) -> str:
    normalized_id = str(id_num).strip().lstrip("'")
    digest = hmac.new(
        key=pepper.encode("utf-8"),
        msg=normalized_id.encode("utf-8"),
        digestmod=hashlib.sha256,
    )
    return digest.hexdigest()


def generate_vn_name(sex: str) -> str:
    if sex == "M":
        return f"{random.choice(LAST_NAMES)} {random.choice(MIDDLE_M)} {random.choice(FIRST_M)}"
    return f"{random.choice(LAST_NAMES)} {random.choice(MIDDLE_F)} {random.choice(FIRST_F)}"


def _format_cell_value(val: object) -> str:
    if val is None:
        return ""
    if isinstance(val, datetime):
        return val.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(val, date):
        return val.strftime("%Y-%m-%d")
    return str(val).strip().lstrip("'")


def _read_excel_sheet_dicts(excel_path: str, sheet_name: str) -> list[dict[str, str]]:
    wb = load_workbook(filename=excel_path, read_only=True, data_only=True)
    try:
        if sheet_name not in wb.sheetnames:
            raise ValueError(f"Không tìm thấy sheet '{sheet_name}' trong {excel_path}")
        ws = wb[sheet_name]
        rows_iter = iter(ws.iter_rows(values_only=True))
        header_row = next(rows_iter, None)
        if not header_row:
            return []

        headers = [_format_cell_value(col) for col in header_row]
        records: list[dict[str, str]] = []
        for raw_row in rows_iter:
            if all(cell is None or _format_cell_value(cell) == "" for cell in raw_row):
                continue
            record = {
                headers[idx]: (_format_cell_value(raw_row[idx]) if idx < len(raw_row) else "")
                for idx in range(len(headers))
                if headers[idx]
            }
            records.append(record)
        return records
    finally:
        wb.close()


def _format_timestamp_for_column(conn, dt_aware: datetime) -> datetime:
    """Định dạng datetime tương thích với kiểu cột departure_time của bảng flights."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT data_type
            FROM information_schema.columns
            WHERE table_schema = 'public'
              AND table_name = 'flights'
              AND column_name = 'departure_time';
            """
        )
        row = cur.fetchone()
    if row and row[0] == "timestamp without time zone":
        return dt_aware.replace(tzinfo=None)
    return dt_aware


def seed_base_50(
    conn=None,
    excel_path: str = EXCEL_PATH,
    pepper: str | None = None,
    test_dsn: str | None = None,
    commit: bool = True,
) -> list[str]:
    """Nạp 50 bản ghi gốc từ Excel vào DB test sau khi xác thực chặt chẽ DB đích."""
    secret_pepper = get_secret_pepper(pepper)
    own_conn = conn is None
    if own_conn:
        dsn = resolve_test_dsn(test_dsn)
        conn = psycopg.connect(dsn)

    try:
        validate_test_database(conn, verify_schema=True)

        flights_records = _read_excel_sheet_dicts(excel_path, "flights")
        ids_records = _read_excel_sheet_dicts(excel_path, "mock_identities")
        tickets_records = _read_excel_sheet_dicts(excel_path, "tickets")

        cancelled_flights = {
            r["flight_id"] for r in flights_records if r.get("status") == "CANCELLED"
        }

        flight_rows = [
            (
                r["flight_id"],
                r["route"],
                r["departure_time"],
                r["gate"],
                r["status"],
            )
            for r in flights_records
        ]

        id_rows = [
            (
                r["mock_identity_id"],
                r["name"],
                r["dob"],
                r["sex"],
                hash_id_number(r["id_number"], secret_pepper),
                f"data/faces/{r['mock_identity_id']}.npy",
            )
            for r in ids_records
        ]

        ticket_rows = []
        for r in tickets_records:
            status = "CANCELLED" if r["flight_id"] in cancelled_flights else r["booking_status"]
            ticket_rows.append(
                (
                    r["ticket_id"],
                    r["passenger_name"],
                    hash_id_number(r["id_number"], secret_pepper),
                    r["flight_id"],
                    r["seat"],
                    status,
                )
            )

        with conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO flights (flight_id, route, departure_time, gate, status)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT DO NOTHING;
                """,
                flight_rows,
            )
            cur.executemany(
                """
                INSERT INTO mock_identities (
                    mock_identity_id, name, dob, sex, id_number_hash, face_ref
                )
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT DO NOTHING;
                """,
                id_rows,
            )
            cur.executemany(
                """
                INSERT INTO tickets (
                    ticket_id,
                    passenger_name,
                    id_number_hash,
                    flight_id,
                    seat,
                    booking_status
                )
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT DO NOTHING;
                """,
                ticket_rows,
            )

        if commit:
            conn.commit()
        return [r["flight_id"] for r in flights_records]
    finally:
        if own_conn:
            conn.close()


def seed_test_fixtures(
    conn=None,
    demo_now: str = DEFAULT_DEMO_NOW,
    test_dsn: str | None = None,
    commit: bool = True,
) -> dict[str, str]:
    """
    Nạp dữ liệu đối chứng cho TC03 và TC06 vào DB test (không sửa file Excel demo).
    Mốc thời gian TC06 tính trực tiếp từ DEMO_NOW (mặc định 2026-11-20T08:00:00+07:00):
      - VN_EARLY: DEMO_NOW + 6 giờ  (còn 360 phút > ngưỡng mở cửa 180 phút)
      - VN_LATE : DEMO_NOW + 10 phút (còn 10 phút  < ngưỡng đóng cửa 30 phút)
    """
    own_conn = conn is None
    if own_conn:
        dsn = resolve_test_dsn(test_dsn)
        conn = psycopg.connect(dsn)

    try:
        validate_test_database(conn, verify_schema=True)

        demo_now_dt = datetime.fromisoformat(demo_now)
        early_dep_dt = _format_timestamp_for_column(conn, demo_now_dt + timedelta(hours=6))
        late_dep_dt = _format_timestamp_for_column(conn, demo_now_dt + timedelta(minutes=10))

        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id_number_hash
                FROM mock_identities
                WHERE mock_identity_id = 'MID000001';
                """
            )
            row_mid = cur.fetchone()
            if not row_mid:
                raise RuntimeError(
                    "Thiếu bản ghi MID000001 trong DB test. Cần chạy seed_base_50() trước."
                )

            cur.execute(
                """
                SELECT flight_id, departure_time
                FROM flights
                WHERE flight_id = 'VN202' AND status = 'ON_TIME';
                """
            )
            row_flt = cur.fetchone()
            if not row_flt:
                raise RuntimeError("Thiếu chuyến bay chuẩn VN202 (ON_TIME) trong DB test.")

            valid_id_hash = row_mid[0]
            vn202_departure = str(row_flt[1])

            # TC03: Trùng 100% id_number_hash của MID000001, chuyến VN202 ON_TIME, SAI họ tên
            cur.execute(
                """
                INSERT INTO tickets (
                    ticket_id,
                    passenger_name,
                    id_number_hash,
                    flight_id,
                    seat,
                    booking_status
                )
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (ticket_id) DO UPDATE
                SET passenger_name = EXCLUDED.passenger_name,
                    id_number_hash = EXCLUDED.id_number_hash,
                    flight_id = EXCLUDED.flight_id,
                    seat = EXCLUDED.seat,
                    booking_status = EXCLUDED.booking_status;
                """,
                (
                    "TK_TEST_TC03",
                    "NGUYEN VAN SAI TEN",
                    valid_id_hash,
                    "VN202",
                    "99A",
                    "CONFIRMED",
                ),
            )

            # TC06: Chuyến ON_TIME ngoài cửa sổ check-in [dep - 180m, dep - 30m]
            cur.execute(
                """
                INSERT INTO flights (flight_id, route, departure_time, gate, status)
                VALUES
                    ('VN_EARLY', 'HAN - SGN', %s, 'G01', 'ON_TIME'),
                    ('VN_LATE',  'HAN - DAD', %s, 'G02', 'ON_TIME')
                ON CONFLICT (flight_id) DO UPDATE
                SET route = EXCLUDED.route,
                    departure_time = EXCLUDED.departure_time,
                    gate = EXCLUDED.gate,
                    status = EXCLUDED.status;
                """,
                (early_dep_dt, late_dep_dt),
            )

            cur.execute(
                """
                INSERT INTO tickets (
                    ticket_id,
                    passenger_name,
                    id_number_hash,
                    flight_id,
                    seat,
                    booking_status
                )
                SELECT
                    'TK_TEST_06E',
                    name,
                    id_number_hash,
                    'VN_EARLY',
                    '98A',
                    'CONFIRMED'
                FROM mock_identities
                WHERE mock_identity_id = 'MID000001'
                ON CONFLICT (ticket_id) DO UPDATE
                SET passenger_name = EXCLUDED.passenger_name,
                    id_number_hash = EXCLUDED.id_number_hash,
                    flight_id = EXCLUDED.flight_id,
                    booking_status = EXCLUDED.booking_status;
                """
            )

            cur.execute(
                """
                INSERT INTO tickets (
                    ticket_id,
                    passenger_name,
                    id_number_hash,
                    flight_id,
                    seat,
                    booking_status
                )
                SELECT
                    'TK_TEST_06L',
                    name,
                    id_number_hash,
                    'VN_LATE',
                    '98B',
                    'CONFIRMED'
                FROM mock_identities
                WHERE mock_identity_id = 'MID000001'
                ON CONFLICT (ticket_id) DO UPDATE
                SET passenger_name = EXCLUDED.passenger_name,
                    id_number_hash = EXCLUDED.id_number_hash,
                    flight_id = EXCLUDED.flight_id,
                    booking_status = EXCLUDED.booking_status;
                """
            )

        if commit:
            conn.commit()

        return {
            "demo_now": demo_now,
            "vn202_departure": vn202_departure,
            "tc03_ticket_id": "TK_TEST_TC03",
            "tc06_early_ticket_id": "TK_TEST_06E",
            "tc06_early_departure": str(early_dep_dt),
            "tc06_late_ticket_id": "TK_TEST_06L",
            "tc06_late_departure": str(late_dep_dt),
        }
    finally:
        if own_conn:
            conn.close()


def scale_test_database(
    target_records: int,
    conn=None,
    flights_list: list[str] | None = None,
    pepper: str | None = None,
    test_dsn: str | None = None,
    commit: bool = True,
) -> None:
    """Mở rộng thêm bản ghi tải trên DB test khi được yêu cầu tường minh."""
    if target_records <= 50:
        return

    random.seed(42)
    secret_pepper = get_secret_pepper(pepper)
    own_conn = conn is None
    if own_conn:
        dsn = resolve_test_dsn(test_dsn)
        conn = psycopg.connect(dsn)

    try:
        validate_test_database(conn, verify_schema=True)

        if not flights_list:
            with conn.cursor() as cur:
                cur.execute("SELECT flight_id FROM flights ORDER BY flight_id;")
                flights_list = [r[0] for r in cur.fetchall()]
        if not flights_list:
            raise RuntimeError("Không có chuyến bay nào trong DB test để mở rộng tải.")

        t0 = time.time()
        batch_size = 10000
        with conn.cursor() as cur:
            for start_idx in range(51, target_records + 1, batch_size):
                end_idx = min(start_idx + batch_size - 1, target_records)
                ids_batch = []
                tickets_batch = []

                for i in range(start_idx, end_idx + 1):
                    sex = random.choice(["M", "F"])
                    name = generate_vn_name(sex)
                    id_num = f"0012{str(random.randint(0, 99)).zfill(2)}{str(i).zfill(6)}"
                    id_hash = hash_id_number(id_num, secret_pepper)
                    seat = f"{random.randint(1, 40)}{random.choice(['A', 'B', 'C', 'D', 'E', 'F'])}"
                    face_ref = f"data/faces/MID{i:06d}.npy"

                    ids_batch.append((f"MID{i:06d}", name, "2000-01-01", sex, id_hash, face_ref))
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

                cur.executemany(
                    """
                    INSERT INTO mock_identities (
                        mock_identity_id, name, dob, sex, id_number_hash, face_ref
                    )
                    VALUES (%s, %s, %s, %s, %s, %s)
                    ON CONFLICT DO NOTHING;
                    """,
                    ids_batch,
                )
                cur.executemany(
                    """
                    INSERT INTO tickets (
                        ticket_id,
                        passenger_name,
                        id_number_hash,
                        flight_id,
                        seat,
                        booking_status
                    )
                    VALUES (%s, %s, %s, %s, %s, %s)
                    ON CONFLICT DO NOTHING;
                    """,
                    tickets_batch,
                )
                if commit:
                    conn.commit()
                print(f" -> Đã nạp xong {end_idx:,}/{target_records:,} bản ghi test...")

        print(f"Hoàn tất mở rộng tải test trong {time.time() - t0:.2f} giây.")
    finally:
        if own_conn:
            conn.close()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Seed dữ liệu kiểm thử cô lập cho PostgreSQL test container."
    )
    parser.add_argument(
        "--test-database-url",
        type=str,
        default=None,
        help="DSN PostgreSQL test tường minh (nếu không truyền sẽ đọc TEST_DATABASE_URL).",
    )
    parser.add_argument(
        "--with-test-fixtures",
        action="store_true",
        help="Nạp thêm dữ liệu đối chứng TC03 và TC06 vào DB test.",
    )
    parser.add_argument(
        "--demo-now",
        type=str,
        default=DEFAULT_DEMO_NOW,
        help=f"Mốc thời gian giả lập DEMO_NOW chuẩn ISO (mặc định: {DEFAULT_DEMO_NOW}).",
    )
    parser.add_argument(
        "--scale-records",
        type=int,
        default=0,
        help="Tùy chọn mở rộng thêm dữ liệu tải (mặc định: 0 = chỉ nạp base 50).",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    dsn = resolve_test_dsn(args.test_database_url)
    pepper = get_secret_pepper()

    with psycopg.connect(dsn) as conn:
        flights = seed_base_50(conn=conn, pepper=pepper, commit=True)
        print(" -> Đã nạp 50 bản ghi chuẩn vào egate_test.")

        if args.with_test_fixtures:
            info = seed_test_fixtures(conn=conn, demo_now=args.demo_now, commit=True)
            print(f" -> Đã nạp fixture TC03 & TC06: {info}")

        if args.scale_records > 50:
            scale_test_database(
                target_records=args.scale_records,
                conn=conn,
                flights_list=flights,
                pepper=pepper,
                commit=True,
            )


if __name__ == "__main__":
    main()
