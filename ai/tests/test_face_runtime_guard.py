"""Weights giả, ảnh decode mock; kiểm orchestration thật, không inference."""

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

np = pytest.importorskip("numpy", reason="Test tổng hợp Face cần NumPy tùy chọn")
pytest.importorskip("cv2", reason="Runtime guard cần bộ xử lý ảnh cục bộ")
pytest.importorskip("scipy", reason="Runtime guard dùng cosine runtime")
from kiosk_ai.face import provenance, shared
from kiosk_ai.face.evaluation import file_sha, make_plan


@pytest.fixture
def run_env(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location(
        "guarded_face_cli", Path(__file__).resolve().parents[1] / "experiments/face_verification.py"
    )
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    package = tmp_path / "package"
    package.mkdir()
    distribution = SimpleNamespace(locate_file=lambda name: package / name)
    monkeypatch.setattr(provenance.importlib.metadata, "distribution", lambda name: distribution)
    monkeypatch.setattr(provenance.importlib.metadata, "version", lambda name: "synthetic")
    for name in (
        "DeepFace.py",
        "modules/representation.py",
        "modules/detection.py",
        "modules/preprocessing.py",
        "modules/modeling.py",
        "commons/backend_utils.py",
        "models/facial_recognition/tf/ArcFace.py",
        "models/face_detection/opencv/OpenCv.py",
    ):
        path = package / "deepface" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# synthetic source; never executed")
    home = tmp_path / "model"
    weights = home / ".deepface/weights"
    weights.mkdir(parents=True)
    weight = weights / "arcface_weights.h5"
    weight.write_bytes(b"SYNTHETIC-WEIGHTS-A-NOT-A-MODEL")
    for name in ("haarcascade_frontalface_default.xml", "haarcascade_eye.xml"):
        path = package / "cv2/data" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"synthetic cascade, not usable")
    monkeypatch.setenv("DEEPFACE_HOME", str(home))
    monkeypatch.setenv("DEEPFACE_BACKEND_ENGINE", "tensorflow")
    root = tmp_path / "images"
    images = []
    for i in range(4):
        for j in range(2):
            path = root / f"I{i}/{j}.jpg"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(f"synthetic non-image {i}-{j}".encode())
            images.append(
                {"path": str(path.relative_to(root)), "identity": f"I{i}", "sha256": file_sha(path)}
            )
    plan = make_plan(images, seed=1, pairs_per_class=1)
    import cv2

    monkeypatch.setattr(cv2, "imread", lambda *a: np.zeros((8, 8, 3), np.uint8))
    monkeypatch.setattr(shared, "get_face_embedding", lambda image: np.ones(512, np.float32))
    from ai.tests.provenance_fixtures import configure_trust
    configure_trust(home, monkeypatch, cv_root=package)
    cache = tmp_path / "cache"

    def score():
        return cli.score_runtime(plan, root, home, cache, "calibration", False, None)

    def mutate():
        weight.write_bytes(b"SYNTHETIC-WEIGHTS-B-NOT-A-MODEL")

    return SimpleNamespace(
        cli=cli,
        home=home,
        cache=cache,
        score=score,
        mutate=mutate,
        root=root,
        plan=plan,
        tmp=tmp_path,
        package=package,
    )


def test_package_cascade_and_unchanged_runtime_reuse_cache(run_env, monkeypatch):
    env = run_env
    record = env.cli.runtime_record(env.home)
    assert record["weights"] == record["face_contract"]["execution_contract"]["weights"]
    result = env.score()
    assert all(row["status"] == "OK" for row in result["pairs"])
    monkeypatch.setattr(shared, "get_face_embedding", lambda image: pytest.fail("cache must hit"))
    assert env.score()["runtime_sha256"] == result["runtime_sha256"]


def test_snapshot_a_to_b_before_first_inference_aborts(run_env, monkeypatch):
    import cv2

    env = run_env
    monkeypatch.setattr(cv2, "imread", lambda *a: env.mutate() or np.zeros((8, 8, 3), np.uint8))
    monkeypatch.setattr(shared, "get_face_embedding", lambda image: pytest.fail("must not infer"))
    with pytest.raises(RuntimeError, match="MODEL_ERROR"):
        env.score()
    assert not list(env.cache.glob("v2/*/runs/*"))


def test_cache_hit_runtime_changes_during_read_aborts(run_env, monkeypatch):
    env = run_env
    env.score()
    before = {str(p): file_sha(p) for p in env.cache.rglob("*") if p.is_file()}
    load = np.load

    def changed(*args, **kwargs):
        value = load(*args, **kwargs)
        env.mutate()
        return value

    monkeypatch.setattr(np, "load", changed)
    with pytest.raises(RuntimeError, match="MODEL_ERROR"):
        env.score()
    assert all(file_sha(Path(p)) == digest for p, digest in before.items())


def test_runtime_changes_during_inference_aborts_without_publishing(run_env, monkeypatch):
    env = run_env
    monkeypatch.setattr(
        shared, "get_face_embedding", lambda image: env.mutate() or np.ones(512, np.float32)
    )
    with pytest.raises(RuntimeError, match="MODEL_ERROR"):
        env.score()
    assert not list(env.cache.glob("v2/*/runs/*"))


def test_change_immediately_before_result_publication_aborts(run_env):
    env = run_env
    result = env.score()
    output = env.tmp / "scores.json"
    env.mutate()
    with pytest.raises(RuntimeError, match="MODEL_ERROR"):
        env.cli.publish_scores(output, result, env.home)
    assert not output.exists()


@pytest.mark.parametrize("warm_cache", [False, True])
def test_runtime_change_before_cache_hit_or_miss_aborts(run_env, monkeypatch, warm_cache):
    env = run_env
    if warm_cache:
        env.score()
    before = {str(p): file_sha(p) for p in env.cache.rglob("*") if p.is_file()}
    original = env.cli.run_pairs

    def changed(*args, **kwargs):
        env.mutate()
        return original(*args, **kwargs)

    monkeypatch.setattr(env.cli, "run_pairs", changed)
    monkeypatch.setattr(shared, "get_face_embedding", lambda image: pytest.fail("must not infer"))
    with pytest.raises(RuntimeError, match="MODEL_ERROR"):
        env.score()
    assert all(file_sha(Path(p)) == value for p, value in before.items())


def test_runtime_change_between_images_keeps_new_cache_private(run_env, monkeypatch):
    import cv2

    env = run_env
    seen = []

    def decode(*args):
        seen.append(1)
        if len(seen) == 2:
            env.mutate()
        return np.zeros((8, 8, 3), np.uint8)

    monkeypatch.setattr(cv2, "imread", decode)
    with pytest.raises(RuntimeError, match="MODEL_ERROR"):
        env.score()
    assert len(seen) == 2
    staged = list(env.cache.glob(".staging/*/*.npy"))
    assert staged and not list(env.cache.glob("v2/*/runs/*"))


def test_change_before_cache_publication_leaves_only_staging(run_env, monkeypatch):
    env = run_env
    original = env.cli.publish_cache

    def changed(*args):
        env.mutate()
        return original(*args)

    monkeypatch.setattr(env.cli, "publish_cache", changed)
    with pytest.raises(RuntimeError, match="MODEL_ERROR"):
        env.score()
    assert list(env.cache.glob(".staging/*/*.npy"))
    assert not list(env.cache.glob("v2/*/runs/*"))


@pytest.mark.parametrize("change", ["engine", "pipeline"])
def test_engine_or_pipeline_change_aborts(run_env, monkeypatch, change):
    import cv2

    env = run_env

    def decode(*args):
        if change == "engine":
            monkeypatch.setenv("DEEPFACE_BACKEND_ENGINE", "onnx")
        else:
            monkeypatch.setitem(provenance.REPRESENT_OPTIONS, "normalization", "ArcFace")
        return np.zeros((8, 8, 3), np.uint8)

    monkeypatch.setattr(cv2, "imread", decode)
    with pytest.raises(RuntimeError, match="MODEL_ERROR"):
        env.score()
    assert not list(env.cache.glob("v2/*/runs/*"))


def test_publication_rechecks_after_serialization_and_never_overwrites(run_env, monkeypatch):
    env = run_env
    result = env.score()
    output = env.tmp / "scores.json"
    env.cli.publish_scores(output, result, env.home)
    before = output.read_bytes()
    with pytest.raises(FileExistsError):
        env.cli.publish_scores(output, result, env.home)
    assert output.read_bytes() == before
    original = env.cli.write_new

    def changed(*args):
        original(*args)
        env.mutate()

    monkeypatch.setattr(env.cli, "write_new", changed)
    with pytest.raises(RuntimeError, match="MODEL_ERROR"):
        env.cli.publish_scores(env.tmp / "other.json", result, env.home)
    assert not (env.tmp / "other.json").exists()


@pytest.mark.parametrize("phase", ["warmup", "representation", "no_face"])
def test_model_errors_are_distinct_from_confirmed_no_face(monkeypatch, phase):
    import sys

    from kiosk_ai.face import embedder

    class FaceNotDetected(ValueError):
        pass

    monkeypatch.setitem(
        sys.modules, "deepface.modules.exceptions", SimpleNamespace(FaceNotDetected=FaceNotDetected)
    )

    def warmup():
        if phase == "warmup":
            raise ValueError("synthetic model initialization error")

    def represent(**kwargs):
        if phase == "no_face":
            raise FaceNotDetected("synthetic detection failure")
        raise ValueError("synthetic model representation failure")

    monkeypatch.setattr(embedder, "warmup_face_model", warmup)
    monkeypatch.setitem(
        sys.modules, "deepface", SimpleNamespace(DeepFace=SimpleNamespace(represent=represent))
    )
    expected = LookupError if phase == "no_face" else RuntimeError
    with pytest.raises(
        expected, match="FACE_NOT_DETECTED" if phase == "no_face" else "MODEL_ERROR"
    ):
        embedder.get_face_embedding(np.zeros((8, 8, 3), np.uint8))


def test_unused_cache_cascades_do_not_change_fingerprint(run_env):
    env = run_env
    before = env.cli.runtime_record(env.home)
    for name in ("haarcascade_frontalface_default.xml", "haarcascade_eye.xml"):
        (env.home / ".deepface/weights" / name).write_bytes(b"unused cascade")
    assert env.cli.runtime_record(env.home) == before


def test_partial_cache_write_aborts_and_is_never_published(run_env, monkeypatch):
    env = run_env

    def partial(path, *args):
        path.write_bytes(b"partial synthetic cache")
        raise OSError("synthetic disk failure")

    monkeypatch.setattr(provenance, "save_reference", partial)
    with pytest.raises(RuntimeError, match="MODEL_ERROR"):
        env.score()
    assert not list(env.cache.glob("v2/*/runs/*"))
    assert list(env.cache.glob(".staging/*/*.npy"))


def test_legacy_cache_is_preserved_but_not_reused(run_env, monkeypatch):
    env = run_env
    legacy = env.cache / "legacy-fingerprint/legacy.npy"
    legacy.parent.mkdir(parents=True)
    legacy.write_bytes(b"old cache must remain unchanged")
    seen = []
    monkeypatch.setattr(
        shared, "get_face_embedding", lambda image: seen.append(1) or np.ones(512, np.float32)
    )
    result = env.score()
    assert seen and all(row["status"] == "OK" for row in result["pairs"])
    assert legacy.read_bytes() == b"old cache must remain unchanged"


@pytest.mark.parametrize("bad", [None, {}, [None]])
def test_malformed_model_response_is_not_no_face(monkeypatch, bad):
    import sys

    from kiosk_ai.face import embedder

    monkeypatch.setattr(embedder, "warmup_face_model", lambda: None)
    monkeypatch.setitem(
        sys.modules,
        "deepface",
        SimpleNamespace(DeepFace=SimpleNamespace(represent=lambda **kw: bad)),
    )
    with pytest.raises(RuntimeError, match="MODEL_ERROR"):
        embedder.get_face_embedding(np.zeros((8, 8, 3), np.uint8))
