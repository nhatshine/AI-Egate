from datetime import UTC, datetime

from app.db.repositories.session_repo import SessionLogEntry
from app.services.metrics_service import compute_metrics, median, percentile


def _e(result: str, **latency: float) -> SessionLogEntry:
    return SessionLogEntry(
        session_id="s", result=result, created_at=datetime.now(UTC), latency=latency
    )


def test_percentile_nearest_rank() -> None:
    values = list(range(1, 101))
    assert percentile(values, 95) == 95
    assert percentile([5.0], 95) == 5.0


def test_percentile_and_median_empty() -> None:
    assert percentile([], 95) is None
    assert median([]) is None


def test_median_odd_and_even() -> None:
    assert median([3.0, 1.0, 2.0]) == 2.0
    assert median([1.0, 2.0, 3.0, 4.0]) == 2.5


def test_compute_counts_pass_fail() -> None:
    m = compute_metrics([_e("PASS"), _e("FAIL"), _e("FAIL")])
    assert (m.total_sessions, m.pass_count, m.fail_count) == (3, 1, 2)


def test_compute_latency_skips_missing_fields() -> None:
    m = compute_metrics([_e("PASS", total_ms=100.0), _e("FAIL", total_ms=300.0), _e("FAIL")])
    assert m.latency["total_ms"].count == 2
    assert m.latency["total_ms"].median_ms == 200.0
    assert m.latency["liveness_ms"].count == 0
    assert m.latency["liveness_ms"].median_ms is None


def test_compute_p95() -> None:
    entries = [_e("PASS", total_ms=float(i)) for i in range(1, 21)]
    assert compute_metrics(entries).latency["total_ms"].p95_ms == 19.0


def test_compute_empty() -> None:
    m = compute_metrics([])
    assert m.total_sessions == 0
    assert m.latency["total_ms"].p95_ms is None