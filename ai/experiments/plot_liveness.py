"""Xem dữ liệu liveness đã thu: bảng thống kê, đếm chớp mắt theo ngưỡng thử, biểu đồ.

Chỉ đọc các file CSV do eval_liveness.py ghi (chỉ có số, không có ảnh). Không có ngưỡng
mặc định: ngưỡng chỉ được truyền vào để xem kết quả đổi thế nào. Việc chọn ngưỡng phải
dựa trên dữ liệu nhiều người và được công bố trong báo cáo (hợp đồng khoản 14.6).
Các lệnh chỉ dùng tập DONE đã kiểm toán/phê duyệt qua approved_runs.csv.
Lệnh vẽ vẫn tạo tệp hình như trước; audit_liveness.py là công cụ chỉ đọc hoàn toàn.

Ví dụ (chạy từ thư mục gốc repo):
    python ai/experiments/plot_liveness.py summary
    python ai/experiments/plot_liveness.py blinks --thresholds T1 T2 --min-frames N
    python ai/experiments/plot_liveness.py plot-run --run-id RUN_ID --thresholds T1 T2
    python ai/experiments/plot_liveness.py plot-hist --scenarios live_natural live_blink
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

from kiosk_ai.liveness.audit import approved_runs
from kiosk_ai.liveness.blink_ear import count_blinks

DEFAULT_RESULTS_DIR = Path(__file__).resolve().parent / "results" / "liveness"


def percentile(values: list[float], q: float) -> float:
    """Phân vị q (0 đến 100) bằng nội suy tuyến tính."""
    if not values:
        raise ValueError("Danh sách rỗng")
    ordered = sorted(values)
    position = (len(ordered) - 1) * q / 100
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def _to_float(text: str | None) -> float | None:
    return None if text in (None, "") else float(text)


def load_runs(results_dir: Path) -> list[dict]:
    """Cùng cổng kiểm toán/phê duyệt với FAR/FRR; không đọc toàn bộ registry."""
    return approved_runs(results_dir)


def _snapshot_frames(run: dict) -> list[dict]:
    return [
        {
            "t_ms": float(row["t_ms"]),
            "n_faces": int(row["n_faces"]),
            "ear_eye_33": _to_float(row["ear_eye_33"]) if sample["ear"] is not None else None,
            "ear_eye_362": _to_float(row["ear_eye_362"]) if sample["ear"] is not None else None,
        }
        for row, sample in zip(run["frame_rows"], run["samples"], strict=True)
    ]


def load_frames(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as handle:
        return [
            {
                "t_ms": float(row["t_ms"]),
                "n_faces": int(row["n_faces"]),
                "ear_eye_33": _to_float(row["ear_eye_33"]),
                "ear_eye_362": _to_float(row["ear_eye_362"]),
            }
            for row in csv.DictReader(handle)
        ]


def mean_ear_series(frames: list[dict]) -> list[float]:
    """EAR trung bình hai mắt, chỉ tính khung có đúng 1 mặt và đủ giá trị hai mắt."""
    return [
        (frame["ear_eye_33"] + frame["ear_eye_362"]) / 2
        for frame in frames
        if frame["n_faces"] == 1
        and frame["ear_eye_33"] is not None
        and frame["ear_eye_362"] is not None
    ]


def run_stats(frames: list[dict]) -> dict:
    series = mean_ear_series(frames)
    stats: dict = {"frames": len(frames), "usable": len(series), "fps": None}
    if len(frames) >= 2:
        span_s = (frames[-1]["t_ms"] - frames[0]["t_ms"]) / 1000
        if span_s > 0:
            stats["fps"] = (len(frames) - 1) / span_s
    if series:
        stats["ear_min"] = min(series)
        stats["ear_p5"] = percentile(series, 5)
        stats["ear_median"] = percentile(series, 50)
        stats["ear_p95"] = percentile(series, 95)
        stats["ear_max"] = max(series)
    return stats


def blink_table(
    series: list[float], thresholds: list[float], min_frames: int
) -> list[tuple[float, int]]:
    return [(threshold, count_blinks(series, threshold, min_frames)) for threshold in thresholds]


def _fmt(value: float | None, digits: int = 3) -> str:
    return "-" if value is None else f"{value:.{digits}f}"


def cmd_summary(results_dir: Path) -> int:
    runs = load_runs(results_dir)
    if not runs:
        print(f"Chưa có dữ liệu trong {results_dir}", file=sys.stderr)
        return 1
    print(
        f"{'run_id':36} {'scenario':13} {'frames':>6} {'fps':>5} "
        f"{'min':>6} {'p5':>6} {'median':>6} {'p95':>6} {'max':>6}"
    )
    for run in runs:
        stats = run_stats(_snapshot_frames(run))
        print(
            f"{run['run_id']:36} {run['scenario']:13} {stats['frames']:>6} "
            f"{_fmt(stats['fps'], 1):>5} {_fmt(stats.get('ear_min')):>6} "
            f"{_fmt(stats.get('ear_p5')):>6} {_fmt(stats.get('ear_median')):>6} "
            f"{_fmt(stats.get('ear_p95')):>6} {_fmt(stats.get('ear_max')):>6}"
        )
    return 0


def cmd_blinks(results_dir: Path, thresholds: list[float], min_frames: int) -> int:
    runs = load_runs(results_dir)
    if not runs:
        print(f"Chưa có dữ liệu trong {results_dir}", file=sys.stderr)
        return 1
    header = " ".join(f"{threshold:>7.3g}" for threshold in thresholds)
    print(f"Số lần chớp theo ngưỡng thử (min-frames={min_frames})")
    print(f"{'run_id':36} {'scenario':13} {header}")
    for run in runs:
        series = mean_ear_series(_snapshot_frames(run))
        counts = " ".join(f"{count:>7}" for _, count in blink_table(series, thresholds, min_frames))
        print(f"{run['run_id']:36} {run['scenario']:13} {counts}")
    return 0


def _figures_dir(results_dir: Path) -> Path:
    path = results_dir / "figures"
    path.mkdir(parents=True, exist_ok=True)
    return path


def cmd_plot_run(results_dir: Path, run_id: str, thresholds: list[float]) -> int:
    run = next((run for run in load_runs(results_dir) if run["run_id"] == run_id), None)
    if run is None:
        print("run_id không thuộc tập đã phê duyệt", file=sys.stderr)
        return 1
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    frames = _snapshot_frames(run)
    nan = float("nan")
    times = [frame["t_ms"] / 1000 for frame in frames]
    figure, axis = plt.subplots(figsize=(10, 4))
    for key in ("ear_eye_33", "ear_eye_362"):
        axis.plot(
            times, [frame[key] if frame[key] is not None else nan for frame in frames], label=key
        )
    for threshold in thresholds:
        axis.axhline(threshold, linestyle="--", linewidth=0.8, color="gray")
    axis.set_xlabel("Time (s)")
    axis.set_ylabel("EAR")
    axis.set_title(run_id)
    axis.legend()
    out = _figures_dir(results_dir) / f"{run_id}.png"
    figure.tight_layout()
    figure.savefig(out, dpi=120)
    plt.close(figure)
    print(f"Đã ghi {out}")
    return 0


def cmd_plot_hist(results_dir: Path, scenarios: list[str]) -> int:
    collected: dict[str, list[float]] = {name: [] for name in scenarios}
    for run in load_runs(results_dir):
        if run["scenario"] in collected:
            collected[run["scenario"]].extend(mean_ear_series(_snapshot_frames(run)))
    data = {name: values for name, values in collected.items() if values}
    if not data:
        print("Không có dữ liệu cho các kịch bản đã chọn", file=sys.stderr)
        return 1
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    low = min(min(values) for values in data.values())
    high = max(max(values) for values in data.values())
    if high == low:
        high = low + 0.01
    figure, axis = plt.subplots(figsize=(8, 4))
    for name, values in data.items():
        axis.hist(
            values,
            bins=40,
            range=(low, high),
            alpha=0.5,
            density=True,
            label=f"{name} (n={len(values)})",
        )
    axis.set_xlabel("Mean EAR of both eyes")
    axis.set_ylabel("Density")
    axis.legend()
    out = _figures_dir(results_dir) / f"hist_{'_'.join(data)}.png"
    figure.tight_layout()
    figure.savefig(out, dpi=120)
    plt.close(figure)
    print(f"Đã ghi {out}")
    return 0


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Xem dữ liệu liveness đã thu (chỉ số, không ảnh)")
    parser.add_argument("--results-dir", type=Path, default=DEFAULT_RESULTS_DIR)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("summary", help="Bảng thống kê từng lần chạy")
    blinks = sub.add_parser("blinks", help="Đếm chớp mắt theo các ngưỡng thử")
    blinks.add_argument("--thresholds", type=float, nargs="+", required=True)
    blinks.add_argument("--min-frames", type=int, required=True)
    plot_run = sub.add_parser("plot-run", help="Vẽ EAR theo thời gian của một lần chạy")
    plot_run.add_argument("--run-id", required=True)
    plot_run.add_argument("--thresholds", type=float, nargs="*", default=[])
    plot_hist = sub.add_parser("plot-hist", help="Vẽ phân bố EAR theo kịch bản")
    plot_hist.add_argument("--scenarios", nargs="+", required=True)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.command == "summary":
        return cmd_summary(args.results_dir)
    if args.command == "blinks":
        return cmd_blinks(args.results_dir, args.thresholds, args.min_frames)
    if args.command == "plot-run":
        return cmd_plot_run(args.results_dir, args.run_id, args.thresholds)
    return cmd_plot_hist(args.results_dir, args.scenarios)


if __name__ == "__main__":
    sys.exit(main())
