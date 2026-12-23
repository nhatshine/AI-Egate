import json
import logging
import subprocess
import sys
from pathlib import Path

import pytest
from app.core.logging import redact


def _run_logging_check(code: str) -> subprocess.CompletedProcess[str]:
    """Configure real sinks in a fresh interpreter, away from pytest's handlers."""
    return subprocess.run(
        [sys.executable, "-B", "-c", (
            "import copy, logging\n"
            "from app.core.logging import configure_logging\n"
            f"configure_logging()\n{code}"
        )],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True, text=True, check=True, timeout=15,
    )


def test_redact_masks_12_digit_id() -> None:
    assert redact("so 012345678901 het") == "so ****8901 het"


def test_redact_masks_9_digit_id() -> None:
    assert redact("cmnd 123456789") == "cmnd ****6789"


def test_redact_keeps_ticket_codes_and_short_numbers() -> None:
    text = "TK000001 mat 120 ms, tong 1850"
    assert redact(text) == text


def test_redact_handles_pipe_separated_qr_string() -> None:
    out = redact("CCCD|MI01|012345678901|NGUYEN VAN A|2000-01-01|M")
    assert "012345678901" not in out
    assert "****8901" in out


def test_log_record_message_is_redacted() -> None:
    _run_logging_check('''
record = logging.getLogRecordFactory()("kiosk.test", logging.INFO, "f.py", 1,
                                       "synthetic number %s", ("012345678901",), None)
assert record.getMessage() == "synthetic number ****8901"
''')


def test_log_record_has_default_request_id() -> None:
    _run_logging_check('''
record = logging.getLogRecordFactory()("kiosk.test", logging.INFO, "f.py", 1,
                                       "SYNTHETIC_MARKER", (), None)
assert record.request_id == "-"
''')


@pytest.mark.parametrize("repeat_configuration", [False, True], ids=["fresh", "configured"])
def test_console_allowlist_and_handler_isolation(
    caplog: pytest.LogCaptureFixture, repeat_configuration: bool,
) -> None:
    root = logging.getLogger()
    handlers = tuple(root.handlers)
    formatters = tuple(handler.formatter for handler in handlers)
    factory = logging.getLogRecordFactory()
    get_message = logging.LogRecord.getMessage
    with caplog.at_level(logging.INFO):
        root.info("SYNTHETIC_BEFORE_CONFIGURATION")
        result = _run_logging_check(f'''
if {repeat_configuration!r}:
    configure_logging()
logging.getLogger("kiosk.test").info("SYNTHETIC_SECRET_MARKER %s", "012345678901")
''')
        root.info("SYNTHETIC_AFTER_CONFIGURATION")
    assert tuple(root.handlers) == handlers
    assert tuple(handler.formatter for handler in handlers) == formatters
    assert logging.getLogRecordFactory() is factory
    assert logging.LogRecord.getMessage is get_message
    assert [record.msg for record in caplog.records] == [
        "SYNTHETIC_BEFORE_CONFIGURATION", "SYNTHETIC_AFTER_CONFIGURATION",
    ]
    assert result.stdout == ""
    assert [json.loads(line) for line in result.stderr.splitlines()] == [
        {"level": "INFO", "event": "application_log", "request_id": "-"},
    ]


def test_args_duoc_giu_nguyen_nhung_message_van_bi_che() -> None:
    _run_logging_check('''
rec = logging.getLogRecordFactory()("uvicorn.test", logging.INFO, "f.py", 1,
                                    "nhan so %s", ("012345678901",), None)
assert rec.args == ("012345678901",)
assert rec.getMessage() == "nhan so ****8901"
''')


def test_args_la_so_nguyen_dai_van_bi_che() -> None:
    _run_logging_check('''
rec = logging.getLogRecordFactory()("uvicorn.test", logging.INFO, "f.py", 1,
                                    "so %d", (123456789012,), None)
assert rec.args == (123456789012,)
assert rec.getMessage() == "so ****9012"
''')


def test_color_message_cua_uvicorn_van_dien_duoc_tham_so() -> None:
    # uvicorn copy record, thay msg bằng color_message rồi gọi getMessage() lại.
    _run_logging_check('''
rec = logging.getLogRecordFactory()("uvicorn.test", logging.INFO, "f.py", 1,
                                    "Started server process [%d]", (4242,), None)
clone = copy.copy(rec)
clone.msg = "Started server process [\\x1b[36m%d\\x1b[0m]"
assert "4242" in clone.getMessage()
''')


def test_access_log_args_van_du_5_gia_tri_de_tach() -> None:
    _run_logging_check('''
args = ("127.0.0.1:5000", "POST", "/api/v1/sessions", "1.1", 201)
rec = logging.getLogRecordFactory()("uvicorn.test", logging.INFO, "f.py", 1,
                                    '%s - "%s %s HTTP/%s" %d', args, None)
assert len(rec.args) == 5
assert rec.args == args
''')
