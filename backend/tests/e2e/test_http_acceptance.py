"""STUB HTTP E2E; never evidence of real AI or participant acceptance.

Catches wrong decisions/codes, missing state transitions/history writes, duplicate
completion, and QR retry corrupting state/TTL. No mock finalize endpoint is used.
"""
import os

import pytest
from app.core.security import mask_id

from .conftest import TOKEN

IMAGE = {"image": ("synthetic.bin", b"synthetic-no-image", "image/jpeg")}
FRAMES = [("frames", (f"synthetic{i}.jpg", b"synthetic-no-face", "image/jpeg"))
          for i in range(3)]
CASES = [
    ("TC01", None, None),
    ("TC02", "ID_MISMATCH", "Số định danh không khớp"),
    ("TC03", "NAME_MISMATCH", "Họ tên không khớp"),
    ("TC04", "TICKET_NOT_FOUND", "Không tìm thấy vé"),
    ("TC05", "FACE_MISMATCH", "Khuôn mặt không khớp"),
    ("TC06", "TICKET_TIME_INVALID", "Vé không hợp lệ theo thời gian"),
    ("TC07", "LIVENESS_FAIL", "Liveness không đạt"),
    ("TC08", None, None),
]


def body(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def history(client):
    return body(client.get("/api/v1/admin/sessions", headers={"X-Admin-Token": TOKEN}))["items"]


def state(client, base, expected, created):
    current = body(client.get(base))
    assert current == {**created, "status": expected}


def unfinished(client, base):
    assert body(client.get(base + "/result"), 409)["error"]["code"] == "INVALID_STATE"
    assert history(client) == []


def unreadable_retries(client, stub, base, step, expected, created):
    for _ in range(3):
        stub.qr_text = None
        assert body(client.post(base + step, files=IMAGE), 422)["error"]["code"] == (
            "QR_UNREADABLE"
        )
        state(client, base, expected, created)
        unfinished(client, base)


@pytest.mark.parametrize("tc,code,message", CASES, ids=[c[0] for c in CASES])
def test_tc01_tc08_http(e2e, trial, tc, code, message, record_property):
    client, stub, settings, ticket, qr, context = e2e
    mode = ("STUB_HTTP_POSTGRES" if context["postgres"] or os.environ.get("QA_E2E_DATABASE_URL")
            else "STUB_HTTP_RAM")
    record_property("mode", mode)
    record_property("trial", trial)
    record_property("ticket", "QA_MISSING (synthetic absent code)" if tc == "TC04" else ticket)
    record_property("expected", f"{tc}: HTTP 200 DONE {'FAIL/' + code if code else 'PASS'}"
                    + ("; QR retry HTTP 422 QR_UNREADABLE, state/TTL/history unchanged"
                       if tc == "TC08" else ""))
    created = body(client.post("/api/v1/sessions"), 201)
    sid = created["session_id"]
    assert created["status"] == "CREATED"
    base = f"/api/v1/sessions/{sid}"
    state(client, base, "CREATED", created)
    unfinished(client, base)
    if tc == "TC06" and not context["postgres"]:
        settings.demo_now = settings.demo_now.replace(hour=4) if trial == 1 else (
            settings.demo_now.replace(hour=7, minute=31) if trial == 2 else
            settings.demo_now.replace(hour=8, minute=1)
        )
    record_property("demo_now", settings.demo_now.isoformat())
    if tc == "TC08":
        unreadable_retries(client, stub, base, "/ticket", "CREATED", created)
    # TC04's absent code is explicitly negative synthetic input, not a claimed dataset ticket.
    stub.qr_text = f"TICKET|{'QA_MISSING' if tc == 'TC04' else ticket}|VN201|23F|SYNTHETIC|"
    response = body(client.post(base + "/ticket", files=IMAGE))
    if tc not in ("TC04", "TC06"):
        assert response["status"] == "TICKET_OK" and response["result"] is None
        assert response["ticket"] == {"ticket_id": ticket, "departure_time": context["departure"]}
        state(client, base, "TICKET_OK", created)
        unfinished(client, base)
        if tc == "TC08":
            unreadable_retries(client, stub, base, "/identity", "TICKET_OK", created)
        parts = qr.split("|")
        if tc == "TC02":
            parts[2] = "990000000099"
        if tc == "TC03" and not context["postgres"]:
            parts[3] = "SYNTHETIC WRONG NAME"
        stub.qr_text = "|".join(parts)
        response = body(client.post(base + "/identity", files=IMAGE))
        if tc not in ("TC02", "TC03"):
            assert response["status"] == "IDENTITY_OK" and response["result"] is None
            state(client, base, "IDENTITY_OK", created)
            unfinished(client, base)
            stub.liveness = tc != "TC07"
            response = body(client.post(base + "/liveness", files=FRAMES))
            if tc != "TC07":
                assert response["status"] == "LIVENESS_OK" and response["result"] is None
                state(client, base, "LIVENESS_OK", created)
                unfinished(client, base)
                if tc == "TC05":
                    stub.similarity = -1.0  # Synthetic score only; existing stub threshold untouched.
                response = body(client.post(base + "/face", files=IMAGE))
    assert response["status"] == "DONE"
    result = response["result"]
    assert result["session_id"] == sid
    assert result["result"] == ("FAIL" if code else "PASS")
    assert result["fail_code"] == code
    assert result["fail_message"] == message
    state(client, base, "DONE", created)
    assert body(client.get(base + "/result")) == result
    rows = history(client)
    assert len(rows) == 1
    row = rows[0]
    assert (row["session_id"], row["result"], row["fail_reason"], row["ticket_id"]) == (
        sid, result["result"], code, None if tc == "TC04" else ticket,
    )
    assert row["id_number_masked"] == (
        None if tc in ("TC04", "TC06") else
        "********0099" if tc == "TC02" else mask_id(qr.split("|")[2])
    )
    assert set(result["latency"]) == {
        "qr_ticket_ms", "db_lookup_ms", "qr_identity_ms", "text_match_ms", "liveness_ms",
        "face_verify_ms", "total_ms",
    }
    assert row["latency"] == {k: v for k, v in result["latency"].items() if v is not None}
    for key in ("qr_ticket_ms", "db_lookup_ms", "total_ms"):
        assert result["latency"][key] >= 0
    for key in ("qr_identity_ms", "text_match_ms", "liveness_ms", "face_verify_ms"):
        reached = (tc not in ("TC04", "TC06") if key in ("qr_identity_ms", "text_match_ms")
                   else tc not in ("TC02", "TC03", "TC04", "TC06") if key == "liveness_ms"
                   else tc in ("TC01", "TC05", "TC08"))
        assert (result["latency"][key] is not None) == reached
        if reached:
            assert result["latency"][key] >= 0
    assert qr.split("|")[2] not in str(response) + str(rows)
    # DONE cannot be mutated/relogged by replay; GET result remains stable.
    stub.qr_text = qr  # Replay valid identity input, even after ticket-stage failures.
    for step, payload in (("ticket", {"data": {"ticket_code": ticket}}),
                          ("identity", {"files": IMAGE}),
                          ("liveness", {"files": FRAMES}), ("face", {"files": IMAGE})):
        assert body(client.post(base + "/" + step, **payload), 409)["error"]["code"] == (
            "INVALID_STATE"
        )
    assert body(client.get(base + "/result")) == result
    assert history(client) == rows
    record_property("actual", f"{tc}: assertions passed; {result['result']}/{code}; history=1; "
                    "DONE replay=409 INVALID_STATE; result stable"
                    + ("; six unreadable requests=422; retries preserved state/TTL/history"
                       if tc == "TC08" else ""))


@pytest.mark.skipif(not os.environ.get("TEST_DATABASE_URL"), reason="NV01 PostgreSQL fixture required")
@pytest.mark.parametrize("tc", ["CANCELLED_TICKET", "CANCELLED_FLIGHT"])
def test_cancelled_booking_and_flight_are_independent(e2e, tc):
    client, _, _, ticket, _, context = e2e
    assert context["postgres"]
    created = body(client.post("/api/v1/sessions"), 201)
    base = f"/api/v1/sessions/{created['session_id']}"
    response = body(client.post(base + "/ticket", data={"ticket_code": ticket}))
    assert response["status"] == "DONE"
    assert response["result"]["fail_code"] == "TICKET_INVALID_STATUS"
    assert response["result"]["result"] == "FAIL"
    assert body(client.get(base + "/result")) == response["result"]
    rows = history(client)
    assert len(rows) == 1 and rows[0]["ticket_id"] == ticket
    assert rows[0]["fail_reason"] == "TICKET_INVALID_STATUS"
