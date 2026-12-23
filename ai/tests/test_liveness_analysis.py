import pytest
from experiments.plot_liveness import (
    blink_table,
    load_frames,
    mean_ear_series,
    percentile,
    run_stats,
)


def test_percentile_interpolates_between_values():
    values = [4.0, 1.0, 3.0, 2.0]
    assert percentile(values, 0) == pytest.approx(1.0)
    assert percentile(values, 50) == pytest.approx(2.5)
    assert percentile(values, 100) == pytest.approx(4.0)


def test_percentile_single_value():
    assert percentile([0.3], 5) == pytest.approx(0.3)


def test_percentile_empty_raises():
    with pytest.raises(ValueError):
        percentile([], 50)


def test_load_frames_parses_types(tmp_path):
    path = tmp_path / "run.csv"
    path.write_text(
        "t_ms,n_faces,ear_eye_33,ear_eye_362,detect_ms\n10.5,1,0.25,0.30,12.0\n43.0,0,,,8.0\n",
        encoding="utf-8",
    )
    frames = load_frames(path)
    assert frames[0] == {"t_ms": 10.5, "n_faces": 1, "ear_eye_33": 0.25, "ear_eye_362": 0.30}
    assert frames[1]["n_faces"] == 0
    assert frames[1]["ear_eye_33"] is None


def test_mean_ear_series_skips_unusable_frames():
    frames = [
        {"t_ms": 0.0, "n_faces": 1, "ear_eye_33": 0.2, "ear_eye_362": 0.4},
        {"t_ms": 33.0, "n_faces": 0, "ear_eye_33": None, "ear_eye_362": None},
        {"t_ms": 66.0, "n_faces": 2, "ear_eye_33": 0.2, "ear_eye_362": 0.2},
    ]
    assert mean_ear_series(frames) == pytest.approx([0.3])


def test_run_stats_computes_fps_and_ear_range():
    frames = [
        {"t_ms": 0.0, "n_faces": 1, "ear_eye_33": 0.3, "ear_eye_362": 0.3},
        {"t_ms": 100.0, "n_faces": 1, "ear_eye_33": 0.1, "ear_eye_362": 0.1},
        {"t_ms": 200.0, "n_faces": 1, "ear_eye_33": 0.2, "ear_eye_362": 0.2},
    ]
    stats = run_stats(frames)
    assert stats["frames"] == 3
    assert stats["usable"] == 3
    assert stats["fps"] == pytest.approx(10.0)
    assert stats["ear_min"] == pytest.approx(0.1)
    assert stats["ear_median"] == pytest.approx(0.2)
    assert stats["ear_max"] == pytest.approx(0.3)


def test_blink_table_depends_on_threshold_and_min_frames():
    series = [0.30, 0.10, 0.10, 0.30, 0.10, 0.30]
    assert blink_table(series, [0.2], 2) == [(0.2, 1)]
    assert blink_table(series, [0.2], 1) == [(0.2, 2)]
    assert blink_table(series, [0.05], 1) == [(0.05, 0)]
