"""Giao thức Face độc lập: identity split, cặp khóa trước và FAR/FRR có coverage.

Chỉ thư viện chuẩn; unit tests không cần ảnh, DeepFace hoặc số liệu bên ngoài.
Đây là giao thức riêng của dự án, không phải LFW 10-fold/6000 pairs.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
from collections import Counter
from itertools import combinations
from pathlib import Path
from statistics import median


class ScoringSystemError(RuntimeError):
    """Lỗi hệ thống toàn run, không được biến thành lỗi dữ liệu từng ảnh."""


class RuntimeChangedError(ScoringSystemError):
    """Lỗi hệ thống toàn run; không được hạ thành lỗi từng ảnh rồi tiếp tục."""


def digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def file_sha(path: Path) -> str:
    result = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def write_new(path: Path, data: object) -> None:
    """Không ghi đè artifact đã khóa hoặc bất cứ dữ liệu cũ nào."""
    content = json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
    with path.open("x", encoding="utf-8") as handle:
        handle.write(content)
        handle.write("\n")


def validate_images(images: list[dict]) -> None:
    paths, hashes, pixels = set(), set(), set()
    for row in images:
        path = Path(row["path"])
        if path.is_absolute() or ".." in path.parts or len(path.parts) != 2:
            raise ValueError("Ảnh phải có đường dẫn tương đối identity/file")
        if path.parts[0] != row["identity"] or not row["identity"]:
            raise ValueError("Identity không khớp thư mục")
        if row["path"] in paths or row["sha256"] in hashes:
            raise ValueError("Trùng ảnh/byte ảnh: cần rà soát, không tự bỏ mẫu")
        if row.get("pixel_sha256") and row["pixel_sha256"] in pixels:
            raise ValueError("Trùng pixel ảnh: cần rà soát")
        paths.add(row["path"])
        hashes.add(row["sha256"])
        if row.get("pixel_sha256"):
            pixels.add(row["pixel_sha256"])
    if not images:
        raise ValueError("Dataset rỗng")


def make_plan(
    images: list[dict],
    seed: int = 20261123,
    fraction: float = 0.7,
    pairs_per_class: int = 1000,
    max_same_per_identity: int = 10,
) -> dict:
    validate_images(images)
    if not 0 < fraction < 1 or pairs_per_class < 1 or max_same_per_identity < 1:
        raise ValueError("Tham số chia tập/tạo cặp không hợp lệ")
    identities = sorted({row["identity"] for row in images})
    rng = random.Random(seed)
    rng.shuffle(identities)
    boundary = int(len(identities) * fraction)
    if min(boundary, len(identities) - boundary) < 2:
        raise ValueError("Mỗi tập cần ít nhất hai danh tính")
    membership = {
        name: "calibration" if i < boundary else "test" for i, name in enumerate(identities)
    }
    entries = [
        {**row, "split": membership[row["identity"]]}
        for row in sorted(images, key=lambda x: x["path"])
    ]
    pairs = []
    for split in ("calibration", "test"):
        by_identity: dict[str, list[str]] = {}
        for row in entries:
            if row["split"] == split:
                by_identity.setdefault(row["identity"], []).append(row["path"])
        same = []
        for paths in by_identity.values():
            # Reservoir: không materialize O(n²) cặp cho danh tính nhiều ảnh.
            reservoir = []
            for index, pair in enumerate(combinations(paths, 2)):
                if len(reservoir) < max_same_per_identity:
                    reservoir.append(pair)
                else:
                    position = rng.randrange(index + 1)
                    if position < max_same_per_identity:
                        reservoir[position] = pair
            same.extend(reservoir)
        if len(same) < pairs_per_class:
            raise ValueError(f"Không đủ cặp same cho {split}: {len(same)}")
        genuine = rng.sample(same, pairs_per_class)
        names = sorted(by_identity)
        capacity = sum(len(by_identity[a]) * len(by_identity[b]) for a, b in combinations(names, 2))
        if capacity < pairs_per_class:
            raise ValueError(f"Không đủ cặp diff cho {split}")
        # Sample identity trước để tránh danh tính nhiều ảnh chi phối diff.
        different: set[tuple[str, str]] = set()
        attempts = 0
        while len(different) < pairs_per_class:
            a, b = rng.sample(names, 2)
            different.add(tuple(sorted((rng.choice(by_identity[a]), rng.choice(by_identity[b])))))
            attempts += 1
            if attempts > max(10000, pairs_per_class * 1000):
                raise ValueError("Không tạo đủ diff duy nhất; giảm số cặp hoặc đổi giao thức")
        for label, selected in (("same", genuine), ("diff", sorted(different))):
            for a, b in sorted(selected):
                key = {"a": a, "b": b, "label": label, "split": split}
                pairs.append({"pair_id": digest(key), **key})
    plan = {
        "protocol": "aiegate-identity-disjoint-v1",
        "seed": seed,
        "calibration_fraction": fraction,
        "pairs_per_class_per_split": pairs_per_class,
        "max_same_per_identity": max_same_per_identity,
        "images": entries,
        "pairs": pairs,
    }
    validate_plan(plan)
    return plan


def validate_plan(plan: dict) -> None:
    if plan["protocol"] != "aiegate-identity-disjoint-v1":
        raise ValueError("Giao thức không được hỗ trợ")
    validate_images(plan["images"])
    images = {row["path"]: row for row in plan["images"]}
    roles: dict[str, set] = {}
    for row in images.values():
        if row["split"] not in {"calibration", "test"}:
            raise ValueError("Split không hợp lệ")
        roles.setdefault(row["identity"], set()).add(row["split"])
    if any(len(splits) != 1 for splits in roles.values()):
        raise ValueError("Identity rò giữa calibration/test")
    seen, ids = set(), set()
    counts: Counter = Counter()
    for row in plan["pairs"]:
        a, b = row["a"], row["b"]
        if a == b or a not in images or b not in images:
            raise ValueError("Cặp tự đối chiếu/không có ảnh")
        expected = "same" if images[a]["identity"] == images[b]["identity"] else "diff"
        if row["label"] != expected or any(images[p]["split"] != row["split"] for p in (a, b)):
            raise ValueError("Nhãn hoặc split cặp không khớp")
        key = tuple(sorted((a, b)))
        if key in seen or row["pair_id"] in ids:
            raise ValueError("Trùng cặp")
        seen.add(key)
        ids.add(row["pair_id"])
        counts[row["split"], row["label"]] += 1
    for split in ("calibration", "test"):
        for label in ("same", "diff"):
            if counts[split, label] != plan["pairs_per_class_per_split"]:
                raise ValueError("Thiếu/thừa cặp so với giao thức khóa")


def run_pairs(plan: dict, split: str, embed, match, pilot: bool = False) -> dict:
    """embed/match là biên suy luận; lỗi ảnh luôn giữ trong mẫu số attempted."""
    validate_plan(plan)
    if split not in {"calibration", "test"} or (pilot and split != "calibration"):
        raise ValueError("Pilot chỉ được dùng calibration")
    pairs = [p for p in plan["pairs"] if p["split"] == split]
    if pilot:
        pairs = [
            p for label in ("same", "diff") for p in [r for r in pairs if r["label"] == label][:10]
        ]
    images = {row["path"]: row for row in plan["images"]}
    statuses: dict[str, str] = {}
    output = []
    for pair in pairs:
        vectors = []
        for path in (pair["a"], pair["b"]):
            if path in statuses and statuses[path] != "OK":
                vectors.append(None)
                continue
            try:
                vectors.append(embed(images[path]))
                statuses[path] = "OK"
            except ScoringSystemError:
                raise
            except LookupError as exc:
                code = str(exc)
                statuses[path] = (
                    code if code in {"FACE_NOT_DETECTED", "MULTIPLE_FACES"} else "MODEL_ERROR"
                )
                vectors.append(None)
            except (OSError, ValueError):
                statuses[path] = "DATA_ERROR"
                vectors.append(None)
            except Exception:  # noqa: BLE001
                statuses[path] = "MODEL_ERROR"
                vectors.append(None)
        row = {
            **pair,
            "status": "ERROR",
            "score": None,
            "errors": [statuses[p] for p in (pair["a"], pair["b"]) if statuses[p] != "OK"],
        }
        if not row["errors"]:
            try:
                result = match(*vectors)
                value = result.get("similarity")
                if (
                    result.get("status") != "ok"
                    or isinstance(value, bool)
                    or not isinstance(value, int | float)
                    or not math.isfinite(value)
                    or not -1 <= value <= 1
                ):
                    raise ValueError("Điểm runtime không hợp lệ")
                row.update(status="OK", score=float(value))
            except Exception:  # noqa: BLE001
                row["errors"] = ["MODEL_ERROR"]
        output.append(row)
    return {
        "kind": "pilot" if pilot else split,
        "plan_sha256": digest(plan),
        "pairs": output,
        "image_statuses": statuses,
        "image_counts": dict(Counter(statuses.values())),
        "image_inventory": {
            "split_total": sum(row["split"] == split for row in plan["images"]),
            "referenced_in_pairs": len(statuses),
            "not_referenced": sum(row["split"] == split for row in plan["images"]) - len(statuses),
        },
    }


def validate_scores(run: dict, plan: dict, split: str) -> None:
    validate_plan(plan)
    if run["kind"] != split or run["plan_sha256"] != digest(plan):
        raise ValueError("Sai split, pilot hoặc plan đã thay đổi")
    expected = {p["pair_id"]: p for p in plan["pairs"] if p["split"] == split}
    seen = set()
    for row in run["pairs"]:
        pid = row["pair_id"]
        if (
            pid in seen
            or pid not in expected
            or any(row[k] != expected[pid][k] for k in expected[pid])
        ):
            raise ValueError("Cặp score trùng/sai provenance")
        seen.add(pid)
        if row["status"] == "OK":
            score = row["score"]
            if (
                isinstance(score, bool)
                or not isinstance(score, int | float)
                or not math.isfinite(score)
                or not -1 <= score <= 1
            ):
                raise ValueError("Score không hợp lệ")
        elif row["status"] != "ERROR" or row["score"] is not None or not row["errors"]:
            raise ValueError("Lỗi xử lý không được coi là điểm hợp lệ")
    if seen != set(expected):
        raise ValueError("Thiếu cặp: không được âm thầm bỏ mẫu lỗi")


def wilson(count: int, total: int) -> list[float] | None:
    if not total:
        return None
    z = 1.96
    p = count / total
    centre = (p + z * z / (2 * total)) / (1 + z * z / total)
    radius = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / (1 + z * z / total)
    return [max(0.0, centre - radius), min(1.0, centre + radius)]


def metrics(run: dict, threshold: float) -> dict:
    if isinstance(threshold, bool) or not math.isfinite(threshold) or not -1 <= threshold <= 1:
        raise ValueError("Threshold phải hữu hạn trong [-1,1]")
    tp = tn = fp = fn = 0
    coverage = {}
    for label in ("same", "diff"):
        rows = [p for p in run["pairs"] if p["label"] == label]
        good = [p for p in rows if p["status"] == "OK"]
        coverage[label] = {
            "attempted": len(rows),
            "processed": len(good),
            "errors": len(rows) - len(good),
            "coverage": len(good) / len(rows) if rows else None,
        }
        for row in good:
            accepted = row["score"] >= threshold
            if label == "same":
                tp += int(accepted)
                fn += int(not accepted)
            else:
                fp += int(accepted)
                tn += int(not accepted)
    return {
        "threshold": threshold,
        "confusion": {"tp": tp, "fn": fn, "fp": fp, "tn": tn},
        "far": {
            "count": fp,
            "denominator": fp + tn,
            "rate": fp / (fp + tn) if fp + tn else None,
            "wilson95": wilson(fp, fp + tn),
        },
        "frr": {
            "count": fn,
            "denominator": fn + tp,
            "rate": fn / (fn + tp) if fn + tp else None,
            "wilson95": wilson(fn, fn + tp),
        },
        "coverage": coverage,
    }


def calibrate(run: dict, plan: dict) -> dict:
    """FAR=0 trên calibration, FRR nhỏ nhất tại ngưỡng đạt được trong [-1,1]."""
    validate_scores(run, plan, "calibration")
    same = [r["score"] for r in run["pairs"] if r["label"] == "same" and r["status"] == "OK"]
    diff = [r["score"] for r in run["pairs"] if r["label"] == "diff" and r["status"] == "OK"]
    if not same or not diff:
        raise ValueError("Cần score xử lý thành công ở cả hai lớp")
    threshold = math.nextafter(max(diff), math.inf)
    if threshold > 1:
        raise ValueError("Không có threshold trong [-1,1] đạt FAR=0 trên calibration")
    result = metrics(run, threshold)
    sweep = [metrics(run, t) for t in sorted({-1.0, 1.0, threshold, *same, *diff})]
    return {
        "threshold": threshold,
        "plan_sha256": digest(plan),
        "calibration_sha256": digest(run),
        "runtime_sha256": run["runtime_sha256"],
        "selection": "nextafter(max_successful_impostor, +inf); score >= threshold",
        "calibration": result,
        "score_distributions": {
            label: {
                "count": len(values),
                "min": min(values),
                "median": median(values),
                "max": max(values),
                "histogram_bins": [(-1 + i / 10) for i in range(21)],
                "histogram_counts": [
                    sum(
                        (-1 + i / 10 <= v < -1 + (i + 1) / 10) or (i == 19 and v == 1)
                        for v in values
                    )
                    for i in range(20)
                ],
            }
            for label, values in (("same", same), ("diff", diff))
        },
        "sweep": sweep,
        "calibration_targets_met_on_processed_pairs": result["frr"]["rate"] <= 0.1,
        "official_threshold": False,
    }


def evaluate(run: dict, plan: dict, lock: dict) -> dict:
    validate_scores(run, plan, "test")
    if (
        lock["plan_sha256"] != digest(plan)
        or run["runtime_sha256"] != lock["runtime_sha256"]
        or run.get("lock_sha256") != digest(lock)
    ):
        raise ValueError("Test không khớp plan/runtime/threshold lock")
    result = metrics(run, lock["threshold"])
    return {
        "plan_sha256": digest(plan),
        "lock_sha256": digest(lock),
        "test_sha256": digest(run),
        "metrics": result,
        "image_counts": run["image_counts"],
        "official_threshold": False,
        "note": "Wilson theo cặp mang tính mô tả; các cặp dùng chung ảnh/người có tương quan. "
        "Không suy ra KPI kiosk hoặc độc lập với dữ liệu pretrained.",
    }
