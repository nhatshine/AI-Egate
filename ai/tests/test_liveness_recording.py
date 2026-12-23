from datetime import UTC, datetime
from pathlib import Path

import pytest
from experiments.eval_liveness import (
    build_run_id,
    encode_frontend_jpeg,
    summarize,
    validate_participant,
)


@pytest.mark.parametrize("code", ["P01", "P10", "P123"])
def test_validate_participant_accepts_codes(code):
    assert validate_participant(code) == code


@pytest.mark.parametrize("code", ["Nam", "p01", "P1", "P1234", "Nguyen Van A"])
def test_validate_participant_rejects_names(code):
    with pytest.raises(ValueError):
        validate_participant(code)


def test_build_run_id_format():
    started = datetime(2026, 11, 8, 12, 0, 5, tzinfo=UTC)
    assert build_run_id("P01", "live_blink", started) == "P01_live_blink_20261108T120005Z"


def test_summarize_counts_only_frames_with_one_face():
    rows = [
        {"n_faces": 1, "ear_eye_33": 0.30, "ear_eye_362": 0.31},
        {"n_faces": 1, "ear_eye_33": 0.10, "ear_eye_362": 0.12},
        {"n_faces": 0, "ear_eye_33": None, "ear_eye_362": None},
        {"n_faces": 2, "ear_eye_33": None, "ear_eye_362": None},
    ]
    summary = summarize(rows)
    assert summary["frames"] == 4
    assert summary["frames_one_face"] == 2
    assert summary["ear_eye_33"]["min"] == pytest.approx(0.10)
    assert summary["ear_eye_33"]["median"] == pytest.approx(0.20)
    assert summary["ear_eye_33"]["max"] == pytest.approx(0.30)


def test_summarize_empty_rows():
    assert summarize([]) == {"frames": 0, "frames_one_face": 0}


def test_frontend_jpeg_16_9_keeps_aspect_ratio():
    cv2 = pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")

    frame = np.full((720, 1280, 3), 128, dtype=np.uint8)
    blob, size = encode_frontend_jpeg(frame, cv2)

    decoded = cv2.imdecode(
        np.frombuffer(blob, dtype=np.uint8),
        cv2.IMREAD_COLOR,
    )
    assert size == (640, 360)
    assert decoded.shape[:2] == (360, 640)


def test_frontend_jpeg_4_3_and_no_upscaling():
    cv2 = pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")

    frame_4_3 = np.full((480, 640, 3), 128, dtype=np.uint8)
    _, size_4_3 = encode_frontend_jpeg(frame_4_3, cv2)
    assert size_4_3 == (640, 480)

    small = np.full((240, 320, 3), 128, dtype=np.uint8)
    _, size_small = encode_frontend_jpeg(small, cv2)
    assert size_small == (320, 240)


def test_frontend_like_capture_limits_frames(monkeypatch):
    import json

    cv2 = pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")
    from experiments import eval_liveness as recording

    class FakeCamera:
        def __init__(self):
            self.released = False
            self.read_count = 0

        def isOpened(self):
            return True

        def set(self, *_args):
            return True

        def read(self):
            self.read_count += 1
            return True, np.full((720, 1280, 3), 128, dtype=np.uint8)

        def release(self):
            self.released = True

    camera = FakeCamera()
    monkeypatch.setattr(cv2, "VideoCapture", lambda *_: camera)

    detected_shapes = []

    class FakeExtractor:
        def __init__(self, _model):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def detect(self, frame):
            detected_shapes.append(frame.shape[:2])
            return []

    monkeypatch.setattr(recording, "FaceLandmarkExtractor", FakeExtractor)

    rows, size, metadata = recording.record_frontend_like(
        camera_index=0,
        duration_s=120,
        width=1280,
        height=720,
        model_path=None,
    )

    assert camera.released
    assert camera.read_count == 160  # 10 warmup + 150 frames
    assert len(rows) == 150
    assert size == (640, 360)
    assert detected_shapes == [(360, 640)] * 150
    assert all(row["n_faces"] == 0 for row in rows)
    assert all(row["ear_eye_33"] is None for row in rows)

    timestamps = [row["t_ms"] for row in rows]
    assert timestamps == sorted(timestamps)
    assert all(t >= 0 for t in timestamps)

    assert metadata["jpeg_frames"] == 150
    assert metadata["output_resolution"] == [640, 360]
    assert metadata["jpeg_quality"] == 80
    assert metadata["timestamps"] == "measured_at_capture"
    assert metadata["total_jpeg_bytes"] <= 30 * 1024 * 1024

    # Metadata phai tuong thich JSON.
    assert json.loads(json.dumps(metadata)) == metadata


def test_frontend_like_releases_camera_on_encode_error(monkeypatch):
    cv2 = pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")
    from experiments import eval_liveness as recording

    class FakeCamera:
        released = False

        def isOpened(self):
            return True

        def set(self, *_args):
            return True

        def read(self):
            return True, np.zeros((480, 640, 3), dtype=np.uint8)

        def release(self):
            self.released = True

    camera = FakeCamera()
    monkeypatch.setattr(cv2, "VideoCapture", lambda *_: camera)

    def fail_encode(*_args):
        raise RuntimeError("JPEG encode failed")

    monkeypatch.setattr(recording, "encode_frontend_jpeg", fail_encode)

    with pytest.raises(RuntimeError, match="JPEG encode failed"):
        recording.record_frontend_like(
            camera_index=0,
            duration_s=4,
            width=640,
            height=480,
            model_path=None,
        )

    assert camera.released


@pytest.mark.parametrize(
    ("jpeg_size", "expected_error"),
    [
        (5 * 1024 * 1024 + 1, "Mot JPEG vuot 5 MiB"),
        (1024 * 1024, "Tong JPEG vuot 30 MiB"),
    ],
)
def test_frontend_like_rejects_oversized_jpeg(monkeypatch, jpeg_size, expected_error):
    cv2 = pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")
    from experiments import eval_liveness as recording

    class FakeCamera:
        def __init__(self):
            self.released = False

        def isOpened(self):
            return True

        def set(self, *_args):
            return True

        def read(self):
            return True, np.zeros((360, 640, 3), dtype=np.uint8)

        def release(self):
            self.released = True

    camera = FakeCamera()
    monkeypatch.setattr(cv2, "VideoCapture", lambda *_args: camera)

    fake_jpeg = bytes(jpeg_size)
    monkeypatch.setattr(
        recording,
        "encode_frontend_jpeg",
        lambda *_args: (fake_jpeg, (640, 360)),
    )

    with pytest.raises(RuntimeError, match=expected_error):
        recording.record_frontend_like(
            camera_index=0,
            duration_s=4,
            width=640,
            height=360,
            model_path=None,
        )

    assert camera.released


def test_frontend_like_main_writes_csv_and_json(tmp_path, monkeypatch):
    import csv
    import json

    from experiments import eval_liveness as recording

    results_dir = tmp_path / "results"
    model_path = tmp_path / "face_landmarker.task"
    model_path.write_bytes(b"fake-test-model")

    monkeypatch.setattr(recording, "git_commit", lambda: "b531c1a")
    # Máy phát triển có /tmp/.git; chỉ mô phỏng temp root ngoài Git cho test I/O.
    git_directory = recording.git_directory
    monkeypatch.setattr(
        recording, "git_directory", lambda p: p != Path("/tmp") and git_directory(p)
    )

    def fake_record(camera_index, duration_s, width, height, model_path):
        assert camera_index == 0
        assert duration_s == 4.0
        assert width == 1280
        assert height == 720

        rows = [
            {
                "t_ms": 0.0,
                "n_faces": 1,
                "ear_eye_33": 0.31,
                "ear_eye_362": 0.32,
                "detect_ms": 12.0,
            },
            {
                "t_ms": 33.4,
                "n_faces": 1,
                "ear_eye_33": 0.12,
                "ear_eye_362": 0.13,
                "detect_ms": 11.0,
            },
        ]
        metadata = {
            "mode": "frontend_like",
            "capture_duration_s": 4.0,
            "capture_fps": 0.5,
            "source_resolutions": [[1280, 720]],
            "output_resolution": [640, 360],
            "jpeg_quality": 80,
            "jpeg_frames": 2,
            "total_jpeg_bytes": 12000,
            "timestamps": "measured_at_capture",
        }
        return rows, (640, 360), metadata

    monkeypatch.setattr(recording, "record_frontend_like", fake_record)

    exit_code = recording.main(
        [
            "--participant",
            "P01",
            "--scenario",
            "live_blink",
            "--lighting",
            "normal",
            "--distance-cm",
            "50",
            "--duration-s",
            "4",
            "--camera",
            "0",
            "--width",
            "1280",
            "--height",
            "720",
            "--countdown-s",
            "0",
            "--model",
            str(model_path),
            "--frontend-like",
            "--output-dir",
            str(results_dir),
        ]
    )

    assert exit_code == 0

    frame_files = list(results_dir.glob("P01_*.csv"))
    metadata_files = list(results_dir.glob("P01_*.capture.json"))

    assert len(frame_files) == 1
    assert len(metadata_files) == 1

    with frame_files[0].open(newline="", encoding="utf-8") as handle:
        frames = list(csv.DictReader(handle))

    assert len(frames) == 2
    assert [float(r["t_ms"]) for r in frames] == [0.0, 33.4]
    assert float(frames[1]["ear_eye_33"]) == 0.12

    with metadata_files[0].open(encoding="utf-8") as handle:
        metadata = json.load(handle)

    assert metadata["mode"] == "frontend_like"
    assert metadata["output_resolution"] == [640, 360]
    assert metadata["jpeg_frames"] == 2

    with (results_dir / "runs.csv").open(newline="", encoding="utf-8") as handle:
        runs = list(csv.DictReader(handle))

    assert len(runs) == 1
    assert runs[0]["participant"] == "P01"
    assert runs[0]["scenario"] == "live_blink"
    from experiments.eval_liveness import sha256_file

    receipt = json.loads((results_dir / "collection_receipt.json").read_text())
    assert receipt["approval"] == "NOT_REVIEWED"
    assert receipt["run_id"] == runs[0]["run_id"]
    for name, sha in receipt["files_sha256"].items():
        assert sha256_file(results_dir / name) == sha
    assert runs[0]["frames"] == "2"
    assert runs[0]["width"] == "640"
    assert runs[0]["height"] == "360"
    assert runs[0]["git_commit"] == "b531c1a"

    # Các view/phê duyệt chỉ là file tổng hợp trong test; không dùng dữ liệu thật.
    from kiosk_ai.liveness.audit import audit_dataset

    with (results_dir / "collection_plan_60.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(
            stream, fieldnames=["participant", "scenario", "repeat", "status", "run_id"]
        )
        writer.writeheader()
        writer.writerow(
            {
                "participant": "P01",
                "scenario": "live_blink",
                "repeat": 1,
                "status": "DONE",
                "run_id": runs[0]["run_id"],
            }
        )
    (results_dir / "excluded_runs.csv").write_text("run_id\n")
    (results_dir / "approved_runs.csv").write_text(
        "run_id,decision,reviewer,reviewed_at,evidence_sha256\n"
    )
    audit = audit_dataset(results_dir)
    assert not audit["analysis_ready"] and audit["selected_run_ids"] == []
    assert audit["errors"] == []
    assert audit["runs"][0]["collection_errors"] == []
    assert audit["runs"][0]["evidence_errors"] == []
    assert audit["runs"][0]["approval"] == "MISSING"
