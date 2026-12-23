"""Test chọn ngưỡng Face Verification từ bảng điểm giả."""

import csv
import importlib.util
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[1] / "experiments" / "eval_face_far_frr.py"
_SPEC = importlib.util.spec_from_file_location("eval_face_far_frr", _PATH)
assert _SPEC is not None
assert _SPEC.loader is not None
mod = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(mod)

GENUINE = [0.62, 0.70, 0.75, 0.81]
IMPOSTOR = [0.05, 0.10, 0.30, 0.45]


def _write(path: Path, rows: list[tuple[str, str, float]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["pair_id", "label", "score"])
        writer.writerows(rows)


def _rows() -> list[tuple[str, str, float]]:
    rows = [(f"g{i}", "same", s) for i, s in enumerate(GENUINE)]
    return rows + [(f"d{i}", "diff", s) for i, s in enumerate(IMPOSTOR)]


def test_load_scores(tmp_path: Path) -> None:
    _write(tmp_path / "s.csv", _rows())
    genuine, impostor = mod.load_scores(tmp_path / "s.csv")
    assert genuine == GENUINE
    assert impostor == IMPOSTOR


def test_load_scores_rejects_bad_input(tmp_path: Path) -> None:
    _write(tmp_path / "a.csv", [("x", "maybe", 0.5)])
    with pytest.raises(ValueError, match="same hoặc diff"):
        mod.load_scores(tmp_path / "a.csv")
    _write(tmp_path / "b.csv", [("x", "same", 1.7)])
    with pytest.raises(ValueError, match="ngoài"):
        mod.load_scores(tmp_path / "b.csv")


def test_recommend_threshold_zero_far() -> None:
    threshold = mod.recommend_threshold(GENUINE, IMPOSTOR, max_far=0.0)
    assert 0.45 < threshold <= 0.62
    r = mod.rates_at(threshold, GENUINE, IMPOSTOR)
    assert r["far"] == (0, 4)
    assert r["frr"] == (0, 4)


def test_recommend_threshold_overlap_gives_frr() -> None:
    genuine = [0.40, 0.70, 0.80]
    impostor = [0.10, 0.50]
    threshold = mod.recommend_threshold(genuine, impostor, max_far=0.0)
    r = mod.rates_at(threshold, genuine, impostor)
    assert r["far"][0] == 0
    assert r["frr"][0] == 1


def test_recommend_requires_both_groups() -> None:
    with pytest.raises(ValueError, match="cả cặp"):
        mod.recommend_threshold([], IMPOSTOR, max_far=0.0)


def test_main(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(tmp_path / "s.csv", _rows())
    argv = ["--scores", str(tmp_path / "s.csv"), "--max-far", "0", "--max-frr", "0.1",
            "--sweep", "0.4:0.6:0.1"]  # fmt: skip
    assert mod.main(argv) == 0
    out = capsys.readouterr().out
    assert "Ngưỡng đề xuất" in out
    assert "ĐẠT" in out
