import dataclasses
import re
from collections.abc import Callable
from pathlib import Path

from app.services.session import SessionRecord

BACKEND = Path(__file__).resolve().parents[2]
REPO = BACKEND.parent
APP_DIR = BACKEND / "app"

WRITE_PATTERNS = re.compile(
    r"imwrite|write_bytes|\.tofile\(|np\.save|numpy\.save|\.save\(|open\([^)]*[\"']w?b"
)
IMAGE_COLUMN_WORDS = re.compile(r"bytea|\bblob\b|\bimage\b|\bphoto\b|\bface_img", re.IGNORECASE)


def _files(*folders: Path) -> set[str]:
    out: set[str] = set()
    for folder in folders:
        if folder.is_dir():
            out |= {str(p) for p in folder.rglob("*") if p.is_file() and p.name != ".gitkeep"}
    return out


def test_backend_code_never_writes_image_or_binary_files() -> None:
    offenders = [
        f"{path.relative_to(APP_DIR)}:{number}"
        for path in APP_DIR.rglob("*.py")
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if WRITE_PATTERNS.search(line)
    ]
    assert offenders == []


def test_schema_has_no_image_or_binary_column() -> None:
    schema = (REPO / "db" / "schema.sql").read_text(encoding="utf-8")
    code = "\n".join(line.split("--")[0] for line in schema.splitlines())
    assert IMAGE_COLUMN_WORDS.findall(code) == []


def test_session_record_holds_no_image_field() -> None:
    names = {f.name for f in dataclasses.fields(SessionRecord)}
    assert not {n for n in names if re.search(r"image|frame|photo|face", n)}


def test_full_flow_leaves_no_file_in_temp_folders(full_flow: Callable[[], str]) -> None:
    watched = (REPO / "data" / "live_tmp", REPO / "data" / "private")
    before = _files(*watched)
    full_flow()
    assert _files(*watched) == before