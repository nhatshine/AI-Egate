"""Tính FAR/FRR liveness từ các CSV EAR đã thu bằng eval_liveness.py.

Chỉ đọc chuỗi số, không dùng ảnh. Ngưỡng và các tham số quyết định bắt buộc
truyền vào, không có mặc định (hợp đồng khoản 14.6).

Chỉ phân tích tập DONE có đủ bằng chứng và phê duyệt ràng buộc SHA-256.
Bắt buộc có collection_plan_60.csv (hoặc --collection-plan) và approved_runs.csv
(hoặc --approved-runs). Không có chế độ tự đọc toàn bộ runs.csv.
Chạy audit_liveness.py để xem lỗi thu, lỗi bằng chứng và thống kê nhận diện;
audit không tự phê duyệt hoặc kết luận PASS/FAIL.
Ví dụ:
  python eval_far_frr.py --sweep 0.10:0.30:0.02 --min-consecutive-frames 2 \
      --min-blinks 1 --min-valid-frames 150
  python eval_far_frr.py --ear-threshold 0.20 --min-consecutive-frames 2 \
      --min-blinks 1 --min-valid-frames 150
"""

from __future__ import annotations

import argparse
import csv
import math
import sys
from collections import Counter
from pathlib import Path
from statistics import mean

from kiosk_ai.liveness.audit import approved_runs
from kiosk_ai.liveness.checker import LivenessConfig, evaluate_ear_series
from kiosk_ai.types import LivenessStatus

DEFAULT_RESULTS_DIR = Path(__file__).resolve().parent / "results" / "liveness"
Z95 = 1.96


def wilson(successes: int, total: int, z: float = Z95) -> tuple[float, float]:
    """Khoảng tin cậy Wilson cho một tỷ lệ. Trả (nan, nan) khi total = 0."""
    if total <= 0:
        return (math.nan, math.nan)
    p = successes / total
    denom = 1 + z * z / total
    centre = (p + z * z / (2 * total)) / denom
    half = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def _to_float(text: str) -> float | None:
    try:
        return float(text)
    except ValueError:
        return None


def load_run(
    path: Path,
    decimate: int = 1,
    start_s: float = 0.0,
    max_seconds: float | None = None,
) -> tuple[list[int], list[float | None]]:
    """Lọc theo timestamp [start, end), rồi lấy mỗi decimate khung."""
    if decimate < 1:
        raise ValueError("--decimate phải >= 1")
    if not math.isfinite(start_s) or start_s < 0:
        raise ValueError("--start-s phải hữu hạn và >= 0")
    if max_seconds is not None and (not math.isfinite(max_seconds) or max_seconds <= 0):
        raise ValueError("--max-seconds phải hữu hạn và > 0")

    n_faces: list[int] = []
    ears: list[float | None] = []
    selected = 0
    start_ms = start_s * 1000
    end_ms = None if max_seconds is None else start_ms + max_seconds * 1000
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames or "t_ms" not in reader.fieldnames:
            raise ValueError(f"CSV thiếu cột t_ms: {path}")
        ear_cols = [c for c in reader.fieldnames if c.startswith("ear_")]
        for row in reader:
            timestamp = float(row["t_ms"])
            if not math.isfinite(timestamp):
                raise ValueError(f"t_ms không hợp lệ: {path}")
            if timestamp < start_ms or (end_ms is not None and timestamp >= end_ms):
                continue
            keep = selected % decimate == 0
            selected += 1
            if not keep:
                continue
            n_faces.append(int(row["n_faces"]))
            values = [_to_float(row[c]) for c in ear_cols]
            if values and all(v is not None for v in values):
                ears.append(mean(v for v in values if v is not None))
            else:
                ears.append(None)
    return n_faces, ears


def load_runs(
    results_dir: Path,
    decimate: int = 1,
    start_s: float = 0.0,
    max_seconds: float | None = None,
    collection_plan: Path | None = None,
    approvals_path: Path | None = None,
) -> list[dict]:
    """Chỉ lấy snapshot đã kiểm toán/phê duyệt; không mở lại CSV sau khi kiểm hash."""
    if decimate < 1 or not math.isfinite(start_s) or start_s < 0:
        raise ValueError("--decimate >= 1 và --start-s hữu hạn, >= 0")
    if max_seconds is not None and (not math.isfinite(max_seconds) or max_seconds <= 0):
        raise ValueError("--max-seconds phải hữu hạn và > 0")
    runs = []
    end_ms = None if max_seconds is None else (start_s + max_seconds) * 1000
    for run in approved_runs(results_dir, collection_plan, approvals_path):
        window = [
            sample
            for sample in run["samples"]
            if sample["t_ms"] >= start_s * 1000 and (end_ms is None or sample["t_ms"] < end_ms)
        ][::decimate]
        runs.append(
            {
                "run_id": run["run_id"],
                "participant": run["participant"],
                "scenario": run["scenario"],
                "n_faces": [s["n_faces"] for s in window],
                "ears": [s["ear"] for s in window],
            }
        )
    return runs


def summarize(
    runs: list[dict],
    config: LivenessConfig,
    genuine: set[str],
    spoof: set[str],
) -> dict:
    """Đếm kết quả theo kịch bản, rồi tính FRR (người thật) và FAR (giả mạo)."""
    by_scenario: dict[str, Counter] = {}
    for run in runs:
        result = evaluate_ear_series(run["n_faces"], run["ears"], config)
        by_scenario.setdefault(run["scenario"], Counter())[result.status] += 1

    def pooled(names: set[str]) -> Counter:
        total: Counter = Counter()
        for name in names:
            total.update(by_scenario.get(name, Counter()))
        return total

    gen, spo = pooled(genuine), pooled(spoof)
    gen_decided = gen[LivenessStatus.PASS] + gen[LivenessStatus.FAIL]
    spo_decided = spo[LivenessStatus.PASS] + spo[LivenessStatus.FAIL]
    return {
        "by_scenario": by_scenario,
        "frr": (gen[LivenessStatus.FAIL], gen_decided),
        "far": (spo[LivenessStatus.PASS], spo_decided),
        "insufficient": (
            gen[LivenessStatus.INSUFFICIENT_DATA],
            spo[LivenessStatus.INSUFFICIENT_DATA],
        ),
    }


def _fmt_rate(count: int, total: int) -> str:
    if total == 0:
        return "n/a (0 mẫu)"
    low, high = wilson(count, total)
    return f"{100 * count / total:.1f}% ({count}/{total}, CI95 {100 * low:.0f}-{100 * high:.0f}%)"


def report_single(summary: dict, config: LivenessConfig) -> str:
    lines = [f"Ngưỡng EAR {config.ear_threshold}, tối thiểu {config.min_blinks} lần chớp"]
    for scenario, counts in sorted(summary["by_scenario"].items()):
        lines.append(
            f"  {scenario}: PASS {counts[LivenessStatus.PASS]}, "
            f"FAIL {counts[LivenessStatus.FAIL]}, "
            f"thiếu dữ liệu {counts[LivenessStatus.INSUFFICIENT_DATA]}"
        )
    lines.append(f"FRR (người thật bị từ chối): {_fmt_rate(*summary['frr'])}")
    lines.append(f"FAR (giả mạo được chấp nhận): {_fmt_rate(*summary['far'])}")
    lines.append(
        f"Thiếu dữ liệu: người thật {summary['insufficient'][0]}, giả mạo {summary['insufficient'][1]}"
    )
    return "\n".join(lines)


def parse_sweep(text: str) -> list[float]:
    start, stop, step = (float(p) for p in text.split(":"))
    if step <= 0 or stop < start:
        raise ValueError("--sweep cần dạng START:STOP:STEP với STEP > 0 và STOP >= START")
    count = round((stop - start) / step) + 1
    return [round(start + i * step, 4) for i in range(count)]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--results-dir", type=Path, default=DEFAULT_RESULTS_DIR)
    parser.add_argument(
        "--collection-plan",
        type=Path,
        help="CSV chọn tập; mặc định collection_plan_60.csv trong results-dir nếu có",
    )
    parser.add_argument("--approved-runs", type=Path, help="CSV phê duyệt gắn SHA-256 bằng chứng")
    parser.add_argument("--decimate", type=int, default=1, help="Lấy mỗi N khung sau lọc thời gian")
    parser.add_argument("--start-s", type=float, default=0.0, help="Thời điểm bắt đầu (giây)")
    parser.add_argument("--max-seconds", type=float, help="Độ dài cửa sổ (giây)")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--ear-threshold", type=float)
    group.add_argument("--sweep", help="START:STOP:STEP, ví dụ 0.10:0.30:0.02")
    parser.add_argument("--min-consecutive-frames", type=int, required=True)
    parser.add_argument("--min-blinks", type=int, required=True)
    parser.add_argument("--min-valid-frames", type=int, required=True)
    parser.add_argument("--genuine", default="live_blink")
    parser.add_argument("--spoof", default="spoof_print,spoof_screen")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.decimate < 1 or not math.isfinite(args.start_s) or args.start_s < 0:
        build_parser().error("--decimate >= 1 và --start-s hữu hạn, >= 0")
    if args.max_seconds is not None and (
        not math.isfinite(args.max_seconds) or args.max_seconds <= 0
    ):
        build_parser().error("--max-seconds phải hữu hạn và > 0")
    try:
        runs = load_runs(
            args.results_dir,
            args.decimate,
            args.start_s,
            args.max_seconds,
            args.collection_plan,
            args.approved_runs,
        )
    except (OSError, ValueError) as error:
        build_parser().error(str(error))
    print(f"Tập phân tích đã kiểm toán/phê duyệt: {len(runs)} lượt", file=sys.stderr)
    genuine = set(args.genuine.split(","))
    spoof = set(args.spoof.split(","))
    thresholds = parse_sweep(args.sweep) if args.sweep else [args.ear_threshold]

    def config_for(threshold: float) -> LivenessConfig:
        return LivenessConfig(
            ear_threshold=threshold,
            min_consecutive_frames=args.min_consecutive_frames,
            min_blinks=args.min_blinks,
            min_valid_frames=args.min_valid_frames,
        )

    if args.ear_threshold is not None:
        config = config_for(args.ear_threshold)
        print(report_single(summarize(runs, config, genuine, spoof), config))
        return 0

    print("ngưỡng | FRR người thật | FAR giả mạo | eyes_closed PASS")
    for threshold in thresholds:
        summary = summarize(runs, config_for(threshold), genuine, spoof)
        closed = summary["by_scenario"].get("eyes_closed", Counter())
        closed_total = sum(closed.values())
        print(
            f"{threshold:.2f} | {_fmt_rate(*summary['frr'])} | {_fmt_rate(*summary['far'])} | "
            f"{closed[LivenessStatus.PASS]}/{closed_total}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
