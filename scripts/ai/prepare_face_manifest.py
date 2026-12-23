"""Import manifest có quyền vào index/plan hiện có; không inference hoặc đổi nhãn."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "ai"))


def no_links(path: Path) -> None:
    if any(p.is_symlink() for p in (path.absolute(), *path.absolute().parents)):
        raise ValueError("Không nhận symlink")


def is_git_directory(path: Path) -> bool:
    return (path / ".git").exists()


def prepare(manifest: Path, images_root: Path, rights: Path, output: Path, pairs: int, seed: int):
    from experiments.face_verification import index_images, rights_record
    from kiosk_ai.face.evaluation import digest, make_plan, validate_images, validate_plan

    for path in (manifest, images_root, rights, output):
        no_links(path)
    if (
        output.exists()
        or not output.parent.is_dir()
        or output.resolve().is_relative_to(images_root.resolve())
        or any(is_git_directory(p) for p in (output.parent, *output.parents))
    ):
        raise ValueError("Output phải mới, ngoài Git/ảnh, parent có sẵn")

    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("JSON có khóa trùng")
            result[key] = value
        return result

    raw = manifest.read_bytes()
    record = json.loads(raw, object_pairs_hook=unique)
    rights_raw = rights.read_bytes()
    json.loads(rights_raw, object_pairs_hook=unique)
    permission = rights_record(rights, record["dataset"])
    if record.get("schema_version") != 1 or pairs < 10:
        raise ValueError("Cần schema1 và >=10 cặp/lớp cho pilot hiện có")
    declared = record["images"]
    validate_images(declared)
    if any(
        "\\" in row["path"]
        or ":" in row["path"]
        or not re.fullmatch(r"[0-9a-f]{64}", row["sha256"])
        or not all(
            isinstance(row.get(k), str) and row[k].strip() for k in ("consent_ref", "rights_ref")
        )
        for row in declared
    ):
        raise ValueError("Thiếu checksum/consent/quyền từng ảnh")
    present = {
        str(p.relative_to(images_root))
        for p in images_root.glob("*/*")
        if p.suffix.lower() in {".jpg", ".jpeg", ".png", ".ppm", ".pgm"}
    }
    if present != {r["path"] for r in declared}:
        raise ValueError("Inventory ảnh thừa/thiếu; dừng trước decode")
    # Kiểm hash trước decode; không tự bỏ bản sao hoặc suy identity từ tên người.
    for row in declared:
        path = images_root / row["path"]
        no_links(path)
        if hashlib.sha256(path.read_bytes()).hexdigest() != row["sha256"]:
            raise ValueError("Ảnh không khớp manifest")
    actual = index_images(images_root)  # reuse decode/pixel-duplicate validation, no model
    if {(r["path"], r["identity"], r["sha256"]) for r in actual} != {
        (r["path"], r["identity"], r["sha256"]) for r in declared
    }:
        raise ValueError("Inventory ảnh thừa/thiếu hoặc sai mapping")
    index = {
        "dataset": record["dataset"],
        "images": actual,
        "rights_record_sha256": digest(permission),
    }
    plan = make_plan(actual, seed=seed, pairs_per_class=pairs)
    plan["index_sha256"] = digest(index)
    validate_plan(plan)
    # Guard source bytes again before publication; no automatic approval or scoring.
    if manifest.read_bytes() != raw or rights.read_bytes() != rights_raw:
        raise ValueError("Manifest/quyền thay đổi khi chuẩn bị")
    for row in actual:
        path = images_root / row["path"]
        no_links(path)
        if hashlib.sha256(path.read_bytes()).hexdigest() != row["sha256"]:
            raise ValueError("Ảnh thay đổi khi chuẩn bị")
    output.mkdir(mode=0o700)  # exclusive directory; partial writes are kept, never reused
    report = {
        "purpose": "PLAN_PREPARATION_NOT_APPROVAL",
        "manifest_sha256": hashlib.sha256(raw).hexdigest(),
        "rights_file_sha256": hashlib.sha256(rights_raw).hexdigest(),
        "identities": len({r["identity"] for r in actual}),
        "images": len(actual),
        "split_identities": {
            s: len({r["identity"] for r in plan["images"] if r["split"] == s})
            for s in ("calibration", "test")
        },
        "plan_sha256": digest(plan),
        "plan_approved": False,
        "inference_executed": False,
    }
    for name, value in (("index.json", index), ("plan.json", plan), ("split-audit.json", report)):
        with (output / name).open("x", encoding="utf-8") as stream:
            os.chmod(stream.fileno(), 0o600)
            json.dump(value, stream, ensure_ascii=False, sort_keys=True, allow_nan=False, indent=2)
            stream.write("\n")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("manifest", "images-root", "rights-record", "output"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--pairs-per-class", type=int, required=True)
    parser.add_argument("--seed", type=int, default=20261123)
    args = parser.parse_args(argv)
    try:
        prepare(
            args.manifest,
            args.images_root,
            args.rights_record,
            args.output,
            args.pairs_per_class,
            args.seed,
        )
    except (OSError, ValueError, TypeError, KeyError):
        print(
            "Chuẩn bị chưa hoàn tất; kiểm manifest/quyền/ảnh/split/output, giữ run dở.",
            file=sys.stderr,
        )
        return 1
    print("Đã tạo index/plan đề xuất; chưa phê duyệt hoặc inference.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
