"""Thống kê từ nhật ký kết quả: median/P95 từng trường latency (Phụ lục 02 mục 5)."""
import math
from collections.abc import Sequence
from dataclasses import dataclass

from app.core.timing import STEP_FIELDS
from app.db.repositories.session_repo import SessionLogEntry

LATENCY_FIELDS = (*STEP_FIELDS, "total_ms")


@dataclass(frozen=True)
class FieldStats:
    count: int
    median_ms: float | None
    p95_ms: float | None


@dataclass(frozen=True)
class Metrics:
    total_sessions: int
    pass_count: int
    fail_count: int
    latency: dict[str, FieldStats]


def percentile(values: Sequence[float], p: float) -> float | None:
    """Phân vị p (0-100) theo nearest-rank. Rỗng thì None."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(p / 100 * len(ordered)))
    return ordered[rank - 1]


def median(values: Sequence[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return round((ordered[mid - 1] + ordered[mid]) / 2, 1)


def compute_metrics(entries: Sequence[SessionLogEntry]) -> Metrics:
    stats: dict[str, FieldStats] = {}
    for name in LATENCY_FIELDS:
        values = [e.latency[name] for e in entries if e.latency.get(name) is not None]
        stats[name] = FieldStats(len(values), median(values), percentile(values, 95))
    passed = sum(1 for e in entries if e.result == "PASS")
    return Metrics(
        total_sessions=len(entries),
        pass_count=passed,
        fail_count=len(entries) - passed,
        latency=stats,
    )