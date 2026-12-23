"""Runner must retain failed/missing samples and never report an incomplete KPI as achieved."""
import math

import httpx
import pytest

from scripts.bench import bench_latency as bench


def test_median_and_nearest_rank_not_interpolated():
    result = bench.stats([float(n) for n in range(1, 21)])
    assert result == {"expected": 20, "attempted": 20, "valid": 20, "missing": 0,
                      "unsubmitted": 0, "median_ms": 10.5, "p95_ms": 19.0,
                      "min_ms": 1.0, "max_ms": 20.0}


@pytest.mark.parametrize("values,expected,valid,missing,median,p95", [
    ([], 0, 0, 0, None, None), ([], 3, 0, 3, None, None),
    ([None, 2.0, None, 4.0], 5, 2, 3, 3.0, 4.0),
    ([0.0], 1, 1, 0, 0.0, 0.0), ([7.0, 1.0, 3.0], 3, 3, 0, 3.0, 7.0),
])
def test_null_empty_missing_are_not_zero(values, expected, valid, missing, median, p95):
    out = bench.stats(values, expected)
    assert (out["valid"], out["missing"], out["median_ms"], out["p95_ms"]) == (
        valid, missing, median, p95,
    )
    assert out["unsubmitted"] == expected - len(values)


@pytest.mark.parametrize("value", [-1, True, math.nan, math.inf, "1"])
def test_invalid_timing_rejected(value):
    with pytest.raises(ValueError):
        bench.stats([value])


@pytest.mark.parametrize("cases,runs,warmup,concurrency,temperature", [
    ([], 3, 0, 1, "warm"), (["TC01", "TC01"], 3, 0, 1, "warm"),
    (["TC09"], 3, 0, 1, "warm"), (["TC01"], 0, 0, 1, "warm"),
    (["TC01"], 3, -1, 1, "warm"), (["TC01"], 3, 0, 0, "warm"),
    (["TC01"], 3, 1, 1, "cold"), (["TC01"], 3, 0, 2, "cold"),
])
def test_invalid_protocol_rejected(cases, runs, warmup, concurrency, temperature):
    with pytest.raises(ValueError):
        bench.validate_plan(cases, runs, warmup, concurrency, temperature)


def test_incomplete_coverage_not_acceptance():
    out = bench.coverage([{"case": "TC01", "trial": n, "phase": "measured", "verified": True}
                          for n in range(1, 4)], 3)
    assert out["complete"] is False
    assert out["missing_cases"] == [f"TC{i:02}" for i in range(2, 9)]


def test_failed_case_cannot_be_counted_as_covered():
    rows = [{"case": tc, "phase": "measured", "verified": tc != "TC08"}
            for tc in bench.CASES for _ in range(3)]
    assert bench.coverage(rows, 3)["complete"] is False


def test_http_error_and_timeout_safe_no_response_echo():
    def handler(request):
        return httpx.Response(503, json={"detail": "private-payload-do-not-export"})
    with (httpx.Client(transport=httpx.MockTransport(handler), base_url="http://localhost") as c,
          pytest.raises(bench.SampleError, match="^HTTP_503$")):
        bench.request_json(c, "GET", "/sessions", 200)
    def timeout(request):
        raise httpx.ReadTimeout("private-payload-do-not-export")
    with (httpx.Client(transport=httpx.MockTransport(timeout), base_url="http://localhost") as c,
          pytest.raises(bench.SampleError, match="^HTTP_TRANSPORT$")):
        bench.request_json(c, "GET", "/sessions", 200)


def test_invalid_json_is_technical_error():
    with (httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text="oops")),
                       base_url="http://localhost") as c,
          pytest.raises(bench.SampleError, match="^INVALID_JSON$")):
        bench.request_json(c, "GET", "/sessions", 200)


def test_history_reconciliation_compares_all_seven_fields_and_decision():
    result = {"session_id": "s", "result": "PASS", "fail_code": None,
              "latency": dict.fromkeys(bench.FIELDS, 1.0)}
    row = {"session_id": "s", "result": "PASS", "fail_reason": None,
           "latency": result["latency"].copy()}
    bench.reconcile(result, [row])
    row["latency"]["total_ms"] = 2.0
    with pytest.raises(bench.SampleError, match="HISTORY_MISMATCH"):
        bench.reconcile(result, [row])
    with pytest.raises(bench.SampleError, match="HISTORY_CARDINALITY"):
        bench.reconcile(result, [])


def test_history_null_matches_omitted_but_missing_result_field_fails():
    result = {"session_id": "s", "result": "FAIL", "fail_code": "ID_MISMATCH",
              "latency": dict.fromkeys(bench.FIELDS)}
    result["latency"]["total_ms"] = 5.0
    row = {"session_id": "s", "result": "FAIL", "fail_reason": "ID_MISMATCH",
           "latency": {"total_ms": 5.0}}
    bench.reconcile(result, [row])
    del result["latency"]["db_lookup_ms"]
    with pytest.raises(bench.SampleError, match="INVALID_TIMING"):
        bench.reconcile(result, [row])


def test_statistics_keep_error_denominator_and_case_cohorts_separate():
    rows = [{"case": tc, "phase": "measured", "verified": verified,
             "error": None if verified else "HTTP_503", "client_http_ms": 10.0,
             "timings": dict.fromkeys(bench.FIELDS, 4.0)}
            for tc, verified in [("TC01", True), ("TC01", False), ("TC04", True)]]
    out = bench.summarize(rows, ["TC01", "TC04"], 3, 0)
    good = out["measured/TC01"]
    assert good["errors"] == 1
    assert good["timings"]["total_ms"]["expected"] == 3
    assert good["timings"]["total_ms"]["missing"] == 2
    assert good["kpi_reference"] == "BLOCKED"
    assert out["measured/TC04"]["expected_result"] == "FAIL_EARLY"


def test_pg_url_rejects_demo_before_connection():
    from scripts.bench.latency_fixture import validate_database_url
    for url in ("postgresql://demo@localhost:5432/demo", "postgresql://qa02a@remote:55440/qa02a_test",
                "postgresql://qa02a@127.0.0.1:55440/qa02a_test?options=-csearch_path=public"):
        with pytest.raises(ValueError):
            validate_database_url(url)


def test_duplicate_trial_does_not_fulfil_coverage():
    rows = [{"case": tc, "trial": 1, "phase": "measured", "verified": True}
            for tc in bench.CASES for _ in range(3)]
    assert bench.coverage(rows, 3)["complete"] is False


def test_http_failure_is_retained_as_one_missing_attempt(monkeypatch):
    def fail(*args, **kwargs):
        raise bench.SampleError("HTTP_503")
    monkeypatch.setattr(bench, "request_json", fail)
    row = bench.sample("http://127.0.0.1:1", "unused", "TC01", 1, "measured")
    assert (row["verified"], row["error"], row["trial"]) == (False, "HTTP_503", 1)
    assert all(value is None for value in row["timings"].values())
    report = bench.summarize([row], ["TC01"], 3, 0)["measured/TC01"]
    assert report["timings"]["total_ms"]["expected"] == 3
    assert report["timings"]["total_ms"]["missing"] == 3
    assert report["timings"]["total_ms"]["unsubmitted"] == 2


def test_pg_environment_override_rejected(monkeypatch):
    from scripts.bench.latency_fixture import validate_database_url
    monkeypatch.setenv("PGHOSTADDR", "192.0.2.1")
    with pytest.raises(ValueError):
        validate_database_url("postgresql://qa02a@127.0.0.1:55440/qa02a_test")


def test_malformed_nested_response_retains_sample(monkeypatch):
    def broken(client, method, path, expected, **kwargs):
        if path == "/sessions":
            return {"session_id": "s"}
        return {"status": "DONE", "result": []}
    monkeypatch.setattr(bench, "request_json", broken)
    row = bench.sample("http://127.0.0.1:1", "unused", "TC04", 1, "measured")
    assert row["verified"] is False and row["error"] == "INVALID_RESPONSE"


def test_requested_db_errors_cannot_return_success():
    report = {"coverage": {"complete": True}, "db_lookup": {
        "stats": {"missing": 30, "valid": 0}, "errors": 30, "kpi_reference": "BLOCKED"}}
    assert bench.exit_status(report) == 2
    report["db_lookup"] = {"stats": {"missing": 0, "valid": 3}, "errors": 0,
                           "kpi_reference": "BLOCKED"}
    assert bench.exit_status(report) == 2


def test_malformed_history_is_safe_and_later_samples_retained(monkeypatch):
    final = {"session_id": "s", "result": "FAIL", "fail_code": "TICKET_NOT_FOUND",
             "latency": {f: 1.0 if f in ("qr_ticket_ms", "db_lookup_ms", "total_ms") else None
                         for f in bench.FIELDS}}
    def broken(client, method, path, expected, **kwargs):
        if path == "/sessions":
            return {"session_id": "s"}
        if path.startswith("/admin"):
            return {"items": [None]}
        if path.endswith("/result"):
            return final
        return {"status": "DONE", "result": final}
    monkeypatch.setattr(bench, "request_json", broken)
    rows = [bench.sample("http://127.0.0.1:1", "unused", "TC04", n, "measured")
            for n in (1, 2)]
    assert len(rows) == 2
    assert all(r["error"] == "INVALID_HISTORY" and not r["verified"] for r in rows)


def test_malformed_retry_error_is_retained(monkeypatch):
    def broken(client, method, path, expected, **kwargs):
        if path == "/sessions":
            return {"session_id": "s"}
        if expected == 422:
            return {"error": None}
        return {"status": "CREATED"}
    monkeypatch.setattr(bench, "request_json", broken)
    row = bench.sample("http://127.0.0.1:1", "unused", "TC08", 1, "measured")
    assert row["verified"] is False and row["error"] == "INVALID_RESPONSE"


def test_face_failure_not_classified_as_early_failure():
    out = bench.summarize([], ["TC05"], 3, 0)
    assert out["measured/TC05"]["expected_result"] == "FAIL_FACE"


def test_slow_outlier_retained_and_kpi_exceedance_reported():
    outlier = bench.stats([1.0] * 29 + [10000.0])
    assert outlier["valid"] == 30 and outlier["max_ms"] == 10000.0
    rows = [{"case": "TC01", "phase": "measured", "verified": True, "error": None,
             "client_http_ms": 7000.0, "timings": dict.fromkeys(bench.FIELDS, 6000.0)}
            for _ in range(3)]
    out = bench.summarize(rows, ["TC01"], 3, 0)["measured/TC01"]
    assert out["kpi_reference"] == "EXCEEDS_REFERENCE"
    assert out["timings"]["total_ms"]["valid"] == 3
