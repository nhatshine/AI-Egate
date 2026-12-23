"""Kiểm toán chỉ đọc dữ liệu Liveness; JSON ra stdout, không ghi/sửa dữ liệu."""

import argparse
import json
from pathlib import Path

from kiosk_ai.liveness.audit import audit_dataset


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--results-dir", type=Path, default=Path(__file__).resolve().parent / "results" / "liveness"
    )
    parser.add_argument("--collection-plan", type=Path)
    parser.add_argument("--approved-runs", type=Path)
    args = parser.parse_args(argv)
    report = audit_dataset(args.results_dir, args.collection_plan, args.approved_runs)
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    return 0 if report["analysis_ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
