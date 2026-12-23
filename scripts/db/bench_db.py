"""Benchmark tra cứu CSDL (Phụ lục 02 mục 3): median và P95, trước và sau khi tạo index.

Cách chạy (pwsh, thư mục gốc repo; URL KHÔNG có +psycopg cũng được, script tự bỏ):
    $env:DATABASE_URL = "postgresql://kiosk:<mật khẩu>@localhost:5432/kiosk"
    python scripts/db/bench_db.py

CẢNH BÁO: script xóa rồi tạo lại hai index phụ idx_ticket_id_hash, idx_ticket_flight
để đo trước/sau. Chỉ chạy trên DB dev đã seed 100.000 bản ghi. Kết thúc, index luôn có lại.
"""
import math
import os
import random
import statistics
import sys
import time
from collections.abc import Callable

import psycopg

REPEATS = 30  # Phụ lục 02 mục 3: mỗi phép đo lặp tối thiểu 30 lần
KPI_P95_MS = 200.0
TOTAL_TICKETS = 100_000

INDEXES = {
    "idx_ticket_id_hash": "CREATE INDEX idx_ticket_id_hash ON tickets(id_number_hash)",
    "idx_ticket_flight": "CREATE INDEX idx_ticket_flight ON tickets(flight_id)",
}

TICKET_SQL = """
    SELECT t.ticket_id, t.passenger_name, t.id_number_hash, t.booking_status,
           f.departure_time, f.status
    FROM tickets t JOIN flights f ON f.flight_id = t.flight_id
    WHERE t.ticket_id = %s
"""
HASH_SQL = "SELECT ticket_id FROM tickets WHERE id_number_hash = %s"
FLIGHT_SQL = "SELECT count(*) FROM tickets WHERE flight_id = %s"


def _say(message: str = "") -> None:
    sys.stdout.write(message + "\n")


def _stats(values: list[float]) -> tuple[float, float]:
    ordered = sorted(values)
    p95 = ordered[max(1, math.ceil(0.95 * len(ordered))) - 1]
    return round(statistics.median(ordered), 2), round(p95, 2)


def _time_each(run: Callable[[object], None], params: list) -> list[float]:
    out = []
    for p in params:
        started = time.perf_counter()
        run(p)
        out.append((time.perf_counter() - started) * 1000)
    return out


def _measure_all(url: str, ticket_ids: list[str], hashes: list[str], flights: list[str]):
    with psycopg.connect(url, autocommit=True) as conn:
        results = {
            "tra vé theo ticket_id (cùng kết nối)": _time_each(
                lambda p: conn.execute(TICKET_SQL, (p,)).fetchall(), ticket_ids
            ),
            "tra theo id_number_hash": _time_each(
                lambda p: conn.execute(HASH_SQL, (p,)).fetchall(), hashes
            ),
            "đếm vé theo flight_id": _time_each(
                lambda p: conn.execute(FLIGHT_SQL, (p,)).fetchall(), flights
            ),
        }

    def with_new_connection(p: str) -> None:
        with psycopg.connect(url, autocommit=True) as c:
            c.execute(TICKET_SQL, (p,)).fetchall()

    # Giống PgTicketRepository: mỗi lần tra mở một kết nối mới.
    results["tra vé theo ticket_id (kết nối mới, như backend)"] = _time_each(
        with_new_connection, ticket_ids
    )
    return results


def main() -> int:
    raw = os.environ.get("DATABASE_URL", "")
    if not raw:
        _say("Thiếu biến môi trường DATABASE_URL.")
        return 2
    url = raw.replace("+psycopg", "", 1)
    random.seed(42)  # cố định để các lần chạy so sánh được với nhau

    with psycopg.connect(url, autocommit=True) as conn:
        total = conn.execute("SELECT count(*) FROM tickets").fetchone()[0]
        if total < TOTAL_TICKETS:
            _say(f"CẢNH BÁO: chỉ có {total:,} vé (cần {TOTAL_TICKETS:,} cho KPI).")
        ids = [f"TK{n:06d}" for n in random.sample(range(1, TOTAL_TICKETS + 1), REPEATS)]
        hashes = [
            r[0]
            for r in conn.execute(
                "SELECT id_number_hash FROM tickets ORDER BY random() LIMIT %s", (REPEATS,)
            ).fetchall()
        ]
        flights = [r[0] for r in conn.execute("SELECT flight_id FROM flights").fetchall()]
        flights = (flights * REPEATS)[:REPEATS]

        _say(f"Số vé: {total:,}. Mỗi phép đo lặp {REPEATS} lần.")
        for name in INDEXES:
            conn.execute(f"DROP INDEX IF EXISTS {name}")
        conn.execute("ANALYZE tickets")
    before = _measure_all(url, ids, hashes, flights)

    with psycopg.connect(url, autocommit=True) as conn:
        for sql in INDEXES.values():
            conn.execute(sql)
        conn.execute("ANALYZE tickets")
    after = _measure_all(url, ids, hashes, flights)

    _say()
    _say("| Phép đo | Trước index: median / P95 (ms) | Sau index: median / P95 (ms) |")
    _say("|---|---|---|")
    for name in before:
        b, a = _stats(before[name]), _stats(after[name])
        _say(f"| {name} | {b[0]} / {b[1]} | {a[0]} / {a[1]} |")

    kpi_p95 = _stats(after["tra vé theo ticket_id (kết nối mới, như backend)"])[1]
    verdict = "ĐẠT" if kpi_p95 <= KPI_P95_MS else "KHÔNG ĐẠT"
    _say()
    _say(f"KPI db_lookup_ms P95 <= {KPI_P95_MS:.0f} ms (100.000 bản ghi, có index): {kpi_p95} ms -> {verdict}")
    _say("Ghi bảng này vào docs/testing/reports/db-benchmark.md.")
    return 0


if __name__ == "__main__":
    sys.exit(main())