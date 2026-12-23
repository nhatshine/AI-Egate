"""Đo thời gian từng bước. 7 trường theo Phụ lục 01 mục 8 của hợp đồng."""
from contextlib import contextmanager
from time import perf_counter

STEP_FIELDS = (
    "qr_ticket_ms",
    "db_lookup_ms",
    "qr_identity_ms",
    "text_match_ms",
    "liveness_ms",
    "face_verify_ms",
)


class StepTimer:
    """Cách dùng:
        timer = StepTimer()
        with timer.measure("db_lookup_ms"):
            ...tra DB...
        timer.as_dict()  # -> {"qr_ticket_ms": None, "db_lookup_ms": 12.3, ..., "total_ms": 40.1}
    """

    def __init__(self) -> None:
        self._start = perf_counter()
        self._ticket_started = False
        self._end: float | None = None
        self.values: dict[str, float | None] = {f: None for f in STEP_FIELDS}

    def start_ticket(self, started_at: float) -> None:
        """First registered ticket attempt wins. Caller serializes registration."""
        if self._end is not None or self._ticket_started:
            return
        self._start = started_at
        self._ticket_started = True

    def freeze(self) -> None:
        """Snapshot at final acceptance, before result construction or history I/O."""
        if self._end is None:
            self._end = perf_counter()

    def discard_finish(self) -> None:
        """Failed history I/O did not publish a final result; keep the original start."""
        self._end = None

    @contextmanager
    def measure(self, field: str):
        if field not in self.values:
            raise ValueError(f"Trường thời gian không tồn tại: {field}")
        t0 = perf_counter()
        try:
            yield
        finally:
            self.values[field] = round((perf_counter() - t0) * 1000, 1)

    def as_dict(self) -> dict[str, float | None]:
        out = dict(self.values)
        end = self._end if self._end is not None else perf_counter()
        out["total_ms"] = round((end - self._start) * 1000, 1)
        return out
