"""Opt-in INT-01A fixture. No DDL, demo connection or base-data reset is allowed."""
import json
import os
import re
import subprocess
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

import psycopg

from scripts.db import seed_mock_data_test as seed

ROOT = Path(__file__).resolve().parents[3]
PEPPER = "int01a-synthetic-test-only-pepper"
PROJECT = "egate-int01a"
VOLUME = f"{PROJECT}_egate-pgdata-test"
NETWORK = f"{PROJECT}_egate-test-net"
TABLE_COLUMNS = {
    "flights": "flight_id,route,departure_time,gate,status",
    "mock_identities": "mock_identity_id,name,dob,sex,id_number_hash,face_ref",
    "tickets": "ticket_id,passenger_name,id_number_hash,flight_id,seat,booking_status",
}


def inspect(kind, name):
    result = subprocess.run(["docker", kind, "inspect", name], capture_output=True,
                            text=True, check=False, timeout=15)
    if result.returncode:
        raise RuntimeError("Test resource isolation inspect unavailable")
    return json.loads(result.stdout)[0]


def assert_container_identity(value, container_id, image_id):
    labels = value["Config"].get("Labels") or {}
    volumes = [m for m in value["Mounts"] if m["Type"] == "volume"]
    if not (
        container_id and image_id and value["Id"] == container_id
        and value["Image"] == image_id and value["Name"] == "/egate-pg-test"
        and value["State"]["Running"]
        and labels.get("com.docker.compose.project") == PROJECT
        and labels.get("com.docker.compose.service") == "postgres-test"
        and value["HostConfig"]["PortBindings"] == {
            "5432/tcp": [{"HostIp": "127.0.0.1", "HostPort": "5433"}]}
        and set(value["NetworkSettings"]["Networks"]) == {NETWORK}
        and len(volumes) == 1 and volumes[0]["Name"] == VOLUME
        and volumes[0]["Destination"] == "/var/lib/postgresql/data" and volumes[0]["RW"]
    ):
        raise RuntimeError("Test resource isolation mismatch; no writes permitted")


def verify_resources():
    value = inspect("container", "egate-pg-test")
    assert_container_identity(value, os.environ.get("INT01A_TEST_CONTAINER_ID"),
                              os.environ.get("INT01A_TEST_IMAGE_ID"))
    for kind, name in (("volume", VOLUME), ("network", NETWORK)):
        if inspect(kind, name).get("Labels", {}).get("com.docker.compose.project") != PROJECT:
            raise RuntimeError("Test resource isolation ownership mismatch")
    binds = {m["Destination"]: m for m in value["Mounts"] if m["Type"] == "bind"}
    for destination, source in (("01-schema.sql", "db/schema.sql"),
                                ("02-indexes.sql", "db/indexes.sql")):
        mount = binds.get("/docker-entrypoint-initdb.d/" + destination)
        if (not mount or mount["RW"] or not mount["Source"].replace("\\", "/").lower()
                .endswith("/" + ROOT.name.lower() + "/" + source)):
            raise RuntimeError("Test resource isolation init mount mismatch")


def verify_schema(conn):
    seed.validate_test_database(conn, verify_schema=True)
    if conn.execute("SELECT current_schema()").fetchone() != ("public",):
        raise RuntimeError("Unexpected test schema")
    rows = conn.execute("""
        SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid), convalidated
        FROM pg_constraint WHERE connamespace='public'::regnamespace
    """).fetchall()
    expected = {
        ("flights", "flights_pkey"): "PRIMARY KEY (flight_id)",
        ("mock_identities", "mock_identities_pkey"): "PRIMARY KEY (mock_identity_id)",
        ("mock_identities", "mock_identities_id_number_hash_key"): "UNIQUE (id_number_hash)",
        ("tickets", "tickets_pkey"): "PRIMARY KEY (ticket_id)",
        ("tickets", "tickets_flight_id_fkey"):
            "FOREIGN KEY (flight_id) REFERENCES flights(flight_id) ON DELETE CASCADE",
        ("verification_sessions", "verification_sessions_pkey"): "PRIMARY KEY (session_id)",
        ("verification_sessions", "verification_sessions_ticket_id_fkey"):
            "FOREIGN KEY (ticket_id) REFERENCES tickets(ticket_id)",
        ("flights", "flights_status_check"):
            "CHECK (status = ANY (ARRAY['ON_TIME','DELAYED','BOARDING','CANCELLED']))",
        ("mock_identities", "mock_identities_sex_check"): "CHECK (sex = ANY (ARRAY['M','F']))",
        ("tickets", "tickets_booking_status_check"):
            "CHECK (booking_status = ANY (ARRAY['CONFIRMED','CANCELLED']))",
        ("verification_sessions", "verification_sessions_verification_result_check"):
            "CHECK (verification_result = ANY (ARRAY['PASS','FAIL']))",
    }

    def normalized(value):
        value = re.sub(r"::(?:character varying|text|bpchar)(?:\[\])?", "", value)
        return re.sub(r"[\s()]", "", value)

    actual = {(table, name): normalized(definition) for table, name, definition, valid in rows
              if valid}
    if actual != {key: normalized(value) for key, value in expected.items()}:
        raise RuntimeError("Test schema constraint drift; no writes permitted")


@contextmanager
def connection(url):
    # Exact NV01 target validation runs BEFORE any connection, then actual resource checks.
    url = seed.resolve_test_dsn(url)
    verify_resources()
    try:
        conn = psycopg.connect(url, connect_timeout=3)
    except psycopg.Error:
        raise RuntimeError("Test database connection unavailable") from None
    with conn:
        verify_schema(conn)
        yield conn


def compare_rows(table, actual, expected, complete):
    for key, value in actual.items():
        if key not in expected:
            raise RuntimeError(f"{table}: unexpected row; refusing seed/reset")
        if value != expected[key]:
            raise RuntimeError(f"{table}: stale row; refusing seed/reset")
    if complete and actual.keys() != expected.keys():
        raise RuntimeError(f"{table}: missing rows after seed")


def expected_dataset():
    path = str(ROOT / seed.EXCEL_PATH)
    flights, identities, tickets = [seed._read_excel_sheet_dicts(path, sheet)
                                     for sheet in TABLE_COLUMNS]
    expected = {
        "flights": {r["flight_id"]: (r["route"], datetime.fromisoformat(r["departure_time"]),
                                     r["gate"], r["status"]) for r in flights},
        "mock_identities": {r["mock_identity_id"]: (
            r["name"], date.fromisoformat(r["dob"]), r["sex"],
            seed.hash_id_number(r["id_number"], PEPPER),
            f"data/faces/{r['mock_identity_id']}.npy") for r in identities},
        "tickets": {r["ticket_id"]: (
            r["passenger_name"], seed.hash_id_number(r["id_number"], PEPPER), r["flight_id"],
            r["seat"], "CANCELLED" if next(f for f in flights if
                f["flight_id"] == r["flight_id"])["status"] == "CANCELLED"
            else r["booking_status"]) for r in tickets},
    }
    identity = expected["mock_identities"]["MID000001"]
    now = datetime.fromisoformat(seed.DEFAULT_DEMO_NOW).replace(tzinfo=None)
    expected["flights"].update({
        "VN_EARLY": ("HAN - SGN", now + timedelta(hours=6), "G01", "ON_TIME"),
        "VN_LATE": ("HAN - DAD", now + timedelta(minutes=10), "G02", "ON_TIME"),
    })
    expected["tickets"].update({
        "TK_TEST_TC03": ("NGUYEN VAN SAI TEN", identity[3], "VN202", "99A", "CONFIRMED"),
        "TK_TEST_06E": (identity[0], identity[3], "VN_EARLY", "98A", "CONFIRMED"),
        "TK_TEST_06L": (identity[0], identity[3], "VN_LATE", "98B", "CONFIRMED"),
    })
    return expected, identities


def verify_rows(conn, expected, complete=True):
    for table, columns in TABLE_COLUMNS.items():
        rows = conn.execute(f"SELECT {columns} FROM {table}").fetchall()
        compare_rows(table, {row[0]: tuple(row[1:]) for row in rows}, expected[table], complete)


@dataclass(repr=False)
class PgFixture:
    url: str = field(repr=False)
    expected: dict = field(repr=False)
    identities: dict = field(repr=False)

    def clear_logs(self):
        # No base-row reset: validate ownership/target/schema AND base rows before log-only DELETE.
        with connection(self.url) as conn:
            verify_rows(conn, self.expected)
            conn.execute("DELETE FROM verification_sessions")

    @contextmanager
    def cancelled_flight_ticket(self):
        """Ephemeral flight-only control; leave the original 50+3 rows intact."""
        code = "TK_INT01A_CF"
        identity = self.expected["mock_identities"]["MID000001"]
        row = (identity[0], identity[3], "VN210", "97A", "CONFIRMED")
        with connection(self.url) as conn:
            verify_rows(conn, self.expected)
            conn.execute("INSERT INTO tickets VALUES (%s,%s,%s,%s,%s,%s)", (code, *row))
        try:
            yield code
        finally:
            with connection(self.url) as conn:
                expected = {**self.expected, "tickets": {**self.expected["tickets"], code: row}}
                verify_rows(conn, expected)
                conn.execute("DELETE FROM verification_sessions WHERE ticket_id=%s", (code,))
                conn.execute("DELETE FROM tickets WHERE ticket_id=%s", (code,))
                verify_rows(conn, self.expected)


def prepare(url):
    expected, identities = expected_dataset()
    with connection(url) as conn:
        if not conn.execute("SELECT pg_try_advisory_xact_lock(370101)").fetchone()[0]:
            raise RuntimeError("Another test seeder owns this fixture")
        verify_rows(conn, expected, complete=False)
        seed.seed_base_50(conn=conn, excel_path=str(ROOT / seed.EXCEL_PATH),
                          pepper=PEPPER, commit=False)
        seed.seed_test_fixtures(conn=conn, demo_now=seed.DEFAULT_DEMO_NOW, commit=False)
        verify_rows(conn, expected)
    return PgFixture(url, expected, {r["mock_identity_id"]: r for r in identities})
