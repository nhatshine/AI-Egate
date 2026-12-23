"""Synthetic PPM only; TEST_ONLY rights are not real dataset authorization."""

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

pytest.importorskip("PIL", reason="Dataset importer uses optional Pillow")


@pytest.fixture
def env(tmp_path, monkeypatch):
    path = Path(__file__).resolve().parents[2] / "scripts/ai/prepare_face_manifest.py"
    spec = importlib.util.spec_from_file_location("face_manifest_cli", path)
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    detector = cli.is_git_directory
    # Test-host /tmp marker is not a repository containing synthetic fixture data.
    monkeypatch.setattr(cli, "is_git_directory", lambda p: p != Path("/tmp") and detector(p))
    images = tmp_path / "images"
    rows = []
    for identity in range(4):
        folder = images / f"TEST_{identity}"
        folder.mkdir(parents=True)
        for repeat in range(4):
            p = folder / f"{repeat}.ppm"
            p.write_bytes(b"P6\n2 2\n255\n" + bytes([identity * 4 + repeat, 22, 33]) * 4)
            rows.append(
                {
                    "path": str(p.relative_to(images)),
                    "identity": folder.name,
                    "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
                    "consent_ref": "TEST_ONLY",
                    "rights_ref": "TEST_ONLY",
                }
            )
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"schema_version": 1, "dataset": "TEST_ONLY", "images": rows}))
    rights = tmp_path / "rights.json"
    rights.write_text(
        json.dumps(
            {
                "dataset": "TEST_ONLY",
                "permitted": True,
                "reviewer": "TEST_ONLY",
                "terms_url": "TEST_ONLY",
                "scope": "TEST_ONLY",
                "reviewed_at": "TEST_ONLY",
            }
        )
    )
    output = tmp_path / "work"
    return cli, manifest, images, rights, output


def test_native_index_plan_and_no_model(env):
    from kiosk_ai.face.evaluation import validate_plan

    cli, manifest, images, rights, output = env
    report = cli.prepare(manifest, images, rights, output, 10, 20261123)
    plan = json.loads((output / "plan.json").read_text())
    validate_plan(plan)
    assert report["inference_executed"] is False and report["plan_approved"] is False
    assert report["images"] == 16 and report["identities"] == 4
    assert len(plan["pairs"]) == 40  # 10 same +10 diff for each split
    assert {r["identity"] for r in plan["images"] if r["split"] == "calibration"}.isdisjoint(
        {r["identity"] for r in plan["images"] if r["split"] == "test"}
    )
    before = (output / "plan.json").read_bytes()
    with pytest.raises(ValueError):
        cli.prepare(manifest, images, rights, output, 10, 20261123)
    assert (output / "plan.json").read_bytes() == before


@pytest.mark.parametrize(
    "problem",
    [
        "duplicate",
        "checksum",
        "consent",
        "identity",
        "rights",
        "capacity",
        "extra",
        "symlink",
        "pixel_duplicate",
        "json_duplicate",
    ],
)
def test_invalid_inputs_fail_before_output(env, problem):
    cli, manifest, images, rights, output = env
    obj = json.loads(manifest.read_text())
    a, b = obj["images"][:2]
    pairs = 10
    if problem == "duplicate":
        b["sha256"] = a["sha256"]
    elif problem == "checksum":
        a["sha256"] = "a" * 64
    elif problem == "consent":
        a["consent_ref"] = ""
    elif problem == "identity":
        a["identity"] = "WRONG"
    elif problem == "rights":
        r = json.loads(rights.read_text())
        r["permitted"] = False
        rights.write_text(json.dumps(r))
    elif problem == "capacity":
        pairs = 1000
    elif problem == "extra":
        (images / a["path"]).with_name("extra.ppm").write_bytes(b"not read")
    elif problem == "symlink":
        p = images / a["path"]
        p.unlink()
        p.symlink_to(images / b["path"])
    elif problem == "pixel_duplicate":
        p = images / b["path"]
        p.write_bytes((images / a["path"]).read_bytes().replace(b"P6\n", b"P6\n#same pixels\n"))
        b["sha256"] = hashlib.sha256(p.read_bytes()).hexdigest()
    manifest.write_text(json.dumps(obj))
    if problem == "json_duplicate":
        manifest.write_text('{"schema_version":1,"schema_version":2}')
    with pytest.raises((ValueError, OSError)):
        cli.prepare(manifest, images, rights, output, pairs, 20261123)
    assert not output.exists()


def test_source_mutation_blocks_publication(env, monkeypatch):
    from kiosk_ai.face import evaluation

    cli, manifest, images, rights, output = env
    original = evaluation.make_plan

    def change(*args, **kwargs):
        result = original(*args, **kwargs)
        manifest.write_bytes(manifest.read_bytes() + b" ")
        return result

    monkeypatch.setattr(evaluation, "make_plan", change)
    with pytest.raises(ValueError, match="thay đổi"):
        cli.prepare(manifest, images, rights, output, 10, 20261123)
    assert not output.exists()
