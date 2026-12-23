import ast
import socket
from collections.abc import Callable
from pathlib import Path

import pytest

APP_DIR = Path(__file__).resolve().parents[2] / "app"

# Thư viện dùng để gọi ra ngoài hoặc dịch vụ đám mây (Điều 13.2, 14.1). psycopg là DB cục bộ nên được phép.
FORBIDDEN_MODULES = {
    "requests", "httpx", "aiohttp", "urllib3", "http", "ftplib", "smtplib", "socket",
    "boto3", "botocore", "openai", "anthropic", "google", "azure", "websockets",
}


def _imported_modules(path: Path) -> set[str]:
    modules: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            modules |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            modules.add(node.module.split(".")[0])
    return modules


def test_backend_code_imports_no_network_client_library() -> None:
    offenders = {
        str(path.relative_to(APP_DIR)): sorted(mods & FORBIDDEN_MODULES)
        for path in APP_DIR.rglob("*.py")
        if (mods := _imported_modules(path)) & FORBIDDEN_MODULES
    }
    assert offenders == {}


LOOPBACK = {"127.0.0.1", "::1", "localhost"}


def test_full_flow_opens_no_network_connection(
    full_flow: Callable[[], str], monkeypatch: pytest.MonkeyPatch
) -> None:
    attempts: list[object] = []
    real_connect = socket.socket.connect

    def guarded(self: socket.socket, address: object) -> None:
        host = address[0] if isinstance(address, tuple) else address
        if host in LOOPBACK:
            return real_connect(self, address)  # nội bộ (asyncio, TestClient): cho qua
        attempts.append(address)
        raise OSError("kết nối ra ngoài bị chặn trong test")

    monkeypatch.setattr(socket.socket, "connect", guarded)
    full_flow()
    assert attempts == []