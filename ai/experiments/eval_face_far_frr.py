"""Chọn ngưỡng Face Verification và tính FAR/FRR từ bảng điểm similarity.

Đầu vào là CSV chỉ có số (không ảnh): pair_id,label,score
  label = same (cặp cùng người) hoặc diff (cặp khác người); score = cosine similarity.
Hợp đồng: FAR = 0% trên tập test và FRR <= 10%. Các mức này phải truyền vào, không có mặc định.

Ví dụ:
  python eval_face_far_frr.py --scores scores.csv --max-far 0 --max-frr 0.10
  python eval_face_far_frr.py --scores scores.csv --max-far 0 --max-frr 0.10 --sweep 0.30:0.70:0.05
"""

from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
from statistics import median

Z95 = 1.96


def wilson(successes: int, total: int, z: float = Z95) -> tuple[float, float]:
    if total <= 0:
        return (math.nan, math.nan)
    p = successes / total
    denom = 1 + z * z / total
    centre = (p + z * z / (2 * total)) / denom
    half = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def load_scores(path: Path) -> tuple[list[float], list[float]]:
    """Trả (điểm cặp cùng người, điểm cặp khác người)."""
    genuine: list[float] = []
    impostor: list[float] = []
    with path.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            label = row["label"].strip().lower()
            score = float(row["score"])
            if not -1.0 <= score <= 1.0 or math.isnan(score):
                raise ValueError(f"Điểm ngoài [-1, 1] ở cặp {row['pair_id']}: {score}")
            if label == "same":
                genuine.append(score)
            elif label == "diff":
                impostor.append(score)
            else:
                raise ValueError(f"label phải là same hoặc diff, gặp: {row['label']}")
    return genuine, impostor


def rates_at(threshold: float, genuine: list[float], impostor: list[float]) -> dict:
    """Chấp nhận khi score >= threshold."""
    false_accept = sum(1 for s in impostor if s >= threshold)
    false_reject = sum(1 for s in genuine if s < threshold)
    return {
        "threshold": threshold,
        "far": (false_accept, len(impostor)),
        "frr": (false_reject, len(genuine)),
    }


def recommend_threshold(genuine: list[float], impostor: list[float], max_far: float) -> float:
    """Ngưỡng nhỏ nhất đạt FAR <= max_far, đặt ở giữa khe hở để có biên an toàn."""
    if not genuine or not impostor:
        raise ValueError("Cần có cả cặp cùng người và cặp khác người")
    candidates = sorted({*genuine, *impostor})
    best: float | None = None
    for idx, value in enumerate(candidates):
        # ngưỡng ngay trên giá trị này (điểm bằng ngưỡng vẫn được chấp nhận)
        above = candidates[idx + 1] if idx + 1 < len(candidates) else value + 1e-6
        threshold = (value + above) / 2
        far = sum(1 for s in impostor if s >= threshold) / len(impostor)
        if far <= max_far:
            best = threshold
            break
    if best is None:
        raise ValueError("Không có ngưỡng nào đạt FAR yêu cầu")
    return best


def fmt(count: int, total: int) -> str:
    if total == 0:
        return "n/a"
    low, high = wilson(count, total)
    return f"{100 * count / total:.1f}% ({count}/{total}, CI95 {100 * low:.0f}-{100 * high:.0f}%)"


def parse_sweep(text: str) -> list[float]:
    start, stop, step = (float(p) for p in text.split(":"))
    if step <= 0 or stop < start:
        raise ValueError("--sweep cần dạng START:STOP:STEP với STEP > 0 và STOP >= START")
    return [round(start + i * step, 4) for i in range(round((stop - start) / step) + 1)]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--scores", type=Path, required=True)
    parser.add_argument("--max-far", type=float, required=True)
    parser.add_argument("--max-frr", type=float, required=True)
    parser.add_argument("--sweep", help="START:STOP:STEP, in bảng FAR/FRR theo ngưỡng")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    genuine, impostor = load_scores(args.scores)
    print(f"Cặp cùng người: {len(genuine)}, cặp khác người: {len(impostor)}")
    print(
        f"Cùng người: min {min(genuine):.4f}, median {median(genuine):.4f} | "
        f"Khác người: median {median(impostor):.4f}, max {max(impostor):.4f}"
    )
    if args.sweep:
        print("ngưỡng | FAR | FRR")
        for threshold in parse_sweep(args.sweep):
            r = rates_at(threshold, genuine, impostor)
            print(f"{threshold:.2f} | {fmt(*r['far'])} | {fmt(*r['frr'])}")
    threshold = recommend_threshold(genuine, impostor, args.max_far)
    result = rates_at(threshold, genuine, impostor)
    frr_ok = result["frr"][0] <= args.max_frr * result["frr"][1]
    print(f"Ngưỡng đề xuất: {threshold:.4f}")
    print(f"FAR: {fmt(*result['far'])}")
    print(
        f"FRR: {fmt(*result['frr'])} -> {'ĐẠT' if frr_ok else 'KHÔNG ĐẠT'} mức yêu cầu {args.max_frr}"
    )
    print("Đoạn ghi vào thresholds.json:")
    print(
        json.dumps(
            {
                "face_verification": {
                    "metric": "cosine_similarity",
                    "threshold": round(threshold, 4),
                }
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
