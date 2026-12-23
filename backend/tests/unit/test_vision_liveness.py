import json
from types import SimpleNamespace

import pytest
from app.core.enums import ErrorCode
from app.core.errors import AppError
from app.services.vision_client import RealVisionClient

KEYS = ("ear_threshold", "min_consecutive_frames", "min_blinks", "min_valid_frames")
GOOD = {"ear_threshold": 0.2, "min_consecutive_frames": 2, "min_blinks": 1, "min_valid_frames": 30}


class FakeConfig:
    @classmethod
    def from_dict(cls, data: dict) -> "FakeConfig":
        missing = [k for k in KEYS if k not in data]
        if missing:
            raise ValueError(", ".join(missing))
        for key in KEYS:
            float(data[key])  # null -> TypeError, giống LivenessConfig thật
        return cls()


def _result(status: str, code: str = "none") -> SimpleNamespace:
    return SimpleNamespace(
        status=SimpleNamespace(value=status), error_code=SimpleNamespace(value=code)
    )


def _client(tmp_path, result=None, section=GOOD):
    doc: dict = {"face_verification": {"threshold": 0.4}}
    if section is not None:
        doc["liveness"] = section
    path = tmp_path / "thresholds.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    seen = SimpleNamespace(frames=None, loads=0, closed=False, warmed=False)
    extractor = SimpleNamespace(close=lambda: setattr(seen, "closed", True))

    def check(frames, ext, config):
        seen.frames = frames
        return result

    def loader() -> SimpleNamespace:
        seen.loads += 1
        return SimpleNamespace(
            extractor=extractor,
            check_liveness=check,
            FrameSample=lambda image, timestamp_ms: SimpleNamespace(
                image=image, timestamp_ms=timestamp_ms
            ),
        )

    client = RealVisionClient(
        thresholds_path=path,
        kit_loader=loader,
        warmup_fn=lambda: setattr(seen, "warmed", True),
        config_loader=FakeConfig.from_dict,
        model_preflight=lambda: None,
    )
    return client, seen


def _code(exc: pytest.ExceptionInfo[AppError]) -> tuple[ErrorCode, int]:
    return exc.value.code, exc.value.status_code


def test_pass_returns_true(tmp_path) -> None:
    client, _ = _client(tmp_path, _result("pass"))
    assert client.liveness_passed([object()]) is True


def test_fail_returns_false(tmp_path) -> None:
    client, _ = _client(tmp_path, _result("fail", "no_liveness_signal"))
    assert client.liveness_passed([object()]) is False


@pytest.mark.parametrize("reason", ["no_face", "multiple_faces", "not_enough_frames"])
def test_insufficient_data_is_422(tmp_path, reason: str) -> None:
    client, _ = _client(tmp_path, _result("insufficient_data", reason))
    with pytest.raises(AppError) as exc:
        client.liveness_passed([object()])
    assert _code(exc) == (ErrorCode.LIVENESS_INSUFFICIENT_DATA, 422)


def test_model_error_is_500(tmp_path) -> None:
    client, _ = _client(tmp_path, _result("insufficient_data", "model_error"))
    with pytest.raises(AppError) as exc:
        client.liveness_passed([object()])
    assert _code(exc) == (ErrorCode.INTERNAL_ERROR, 500)


def test_missing_liveness_section_is_503(tmp_path) -> None:
    client, _ = _client(tmp_path, _result("pass"), section=None)
    with pytest.raises(AppError) as exc:
        client.liveness_passed([object()])
    assert _code(exc) == (ErrorCode.INTERNAL_ERROR, 503)


def test_null_values_are_503_never_pass(tmp_path) -> None:
    client, seen = _client(tmp_path, _result("pass"), section=dict.fromkeys(KEYS))
    with pytest.raises(AppError) as exc:
        client.liveness_passed([object()])
    assert _code(exc) == (ErrorCode.INTERNAL_ERROR, 503)
    assert seen.loads == 0
    assert seen.frames is None


def test_missing_landmark_model_is_503(tmp_path) -> None:
    path = tmp_path / "thresholds.json"
    path.write_text(json.dumps({"liveness": GOOD}), encoding="utf-8")

    def loader() -> None:
        raise FileNotFoundError("face_landmarker.task")

    client = RealVisionClient(
        thresholds_path=path, kit_loader=loader, config_loader=FakeConfig.from_dict,
        model_preflight=lambda: None,
    )
    with pytest.raises(AppError) as exc:
        client.liveness_passed([object()])
    assert _code(exc) == (ErrorCode.INTERNAL_ERROR, 503)


def test_frames_get_ordered_timestamps_from_zero(tmp_path) -> None:
    client, seen = _client(tmp_path, _result("pass"))
    client.liveness_passed(["a", "b", "c"])
    assert [f.timestamp_ms for f in seen.frames] == [0, 33, 66]
    assert [f.image for f in seen.frames] == ["a", "b", "c"]


def test_extractor_is_loaded_once(tmp_path) -> None:
    client, seen = _client(tmp_path, _result("pass"))
    client.liveness_passed([object()])
    client.liveness_passed([object()])
    assert seen.loads == 1


def test_close_closes_extractor_and_is_safe_when_unused(tmp_path) -> None:
    client, seen = _client(tmp_path, _result("pass"))
    client.close()  # chưa nạp gì: không lỗi
    assert seen.closed is False
    client.liveness_passed([object()])
    client.close()
    assert seen.closed is True


def test_warmup_calls_warmup_function(tmp_path) -> None:
    client, seen = _client(tmp_path, _result("pass"))
    client.warmup()
    assert seen.warmed is True


@pytest.mark.parametrize("section", [None, {}, dict.fromkeys(KEYS), {**GOOD, "ear_threshold": "bad"}])
def test_invalid_config_does_not_load_kit_check_or_warmup(tmp_path, section):
    client, seen = _client(tmp_path, _result("pass"), section=section)
    for operation in (lambda: client.liveness_passed([object()]), client.warmup):
        with pytest.raises(AppError) as exc:
            operation()
        assert _code(exc) == (ErrorCode.INTERNAL_ERROR, 503)
    assert seen.loads == 0
    assert seen.frames is None
    assert seen.warmed is False


def test_config_is_revalidated_before_reusing_loaded_extractor(tmp_path):
    client, seen = _client(tmp_path, _result("pass"))
    assert client.liveness_passed(["first"]) is True
    (tmp_path / "thresholds.json").write_text(
        json.dumps({"liveness": dict.fromkeys(KEYS)}), encoding="utf-8"
    )
    with pytest.raises(AppError) as exc:
        client.liveness_passed(["second"])
    assert _code(exc) == (ErrorCode.INTERNAL_ERROR, 503)
    assert seen.loads == 1
    assert [frame.image for frame in seen.frames] == ["first"]
    client.close()
    client.close()
    assert seen.closed is True


def test_config_loader_runs_inside_existing_liveness_lock(tmp_path):
    client, _ = _client(tmp_path, _result("pass"))
    def config_loader(data):
        assert client._lock.locked()
        return FakeConfig.from_dict(data)
    client._config_loader = config_loader
    assert client.liveness_passed([object()]) is True


def test_liveness_rejects_contract_mutation_after_checker(tmp_path):
    client, seen = _client(tmp_path, _result("pass"))
    contracts = iter([{"model": "before"}, {"model": "after"}])
    client._model_preflight = lambda: next(contracts)
    with pytest.raises(AppError) as exc:
        client.liveness_passed([object()])
    assert _code(exc) == (ErrorCode.INTERNAL_ERROR, 503)
    assert seen.loads == 1 and seen.frames is not None
    client.close()
    assert seen.closed is True


@pytest.mark.parametrize("in_place", [False, True], ids=["fresh-contract", "same-object-mutated"])
def test_cached_extractor_rejects_new_valid_contract_until_close(
    tmp_path, tmp_path_factory, monkeypatch, in_place
):
    import copy
    import hashlib
    import os
    from pathlib import Path

    pytest.importorskip("kiosk_ai")
    from kiosk_ai.face import provenance

    from ai.tests.provenance_fixtures import configure_trust

    current = configure_trust(tmp_path_factory.mktemp("cached-contract-trust"), monkeypatch)
    original = copy.deepcopy(current)
    client, seen = _client(tmp_path, _result("pass"))
    client._model_preflight = lambda: current
    assert client.liveness_passed(["first"]) is True
    first_frames = seen.frames
    assert seen.loads == 1

    # Both A and B pass the real validator with synthetic trust inputs at their own time.
    # Only the approved receipt changes; reusing the extractor still requires rejection.
    receipt_path = Path(os.environ["EGATE_RUNTIME_RECEIPT"])
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    receipt["approval"]["decision_ref"] = "TEST:second-approved-contract"
    receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
    monkeypatch.setenv("EGATE_RUNTIME_RECEIPT_SHA256",
                      hashlib.sha256(receipt_path.read_bytes()).hexdigest())
    next_contract = provenance.runtime_contract()
    assert next_contract != original
    if in_place:
        current.clear()
        current.update(next_contract)
    else:
        current = next_contract

    with pytest.raises(AppError) as exc:
        client.liveness_passed(["second"])
    assert _code(exc) == (ErrorCode.INTERNAL_ERROR, 503)
    assert seen.loads == 1  # No automatic reload.
    assert seen.frames is first_frames  # Checker was not called again.
    assert seen.closed is False

    client.close()
    client.close()
    assert seen.closed is True
    assert client.liveness_passed(["after-explicit-close"]) is True
    assert seen.loads == 2
    assert [frame.image for frame in seen.frames] == ["after-explicit-close"]
    client.close()
