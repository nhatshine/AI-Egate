from app.middleware.rate_limit import AdminRateLimitMiddleware, SlidingWindowLimiter
from fastapi import FastAPI
from fastapi.testclient import TestClient


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_limiter_allows_up_to_limit_then_blocks() -> None:
    limiter = SlidingWindowLimiter(limit=2, window_seconds=60, clock=FakeClock())
    assert limiter.check("a") == 0
    assert limiter.check("a") == 0
    assert limiter.check("a") == 60  # phải chờ đủ cửa sổ


def test_limiter_frees_after_window() -> None:
    clock = FakeClock()
    limiter = SlidingWindowLimiter(limit=1, window_seconds=60, clock=clock)
    assert limiter.check("a") == 0
    assert limiter.check("a") > 0
    clock.now = 61
    assert limiter.check("a") == 0


def test_limiter_keys_are_independent() -> None:
    limiter = SlidingWindowLimiter(limit=1, window_seconds=60, clock=FakeClock())
    assert limiter.check("a") == 0
    assert limiter.check("b") == 0
    assert limiter.check("a") > 0


def test_middleware_limits_admin_path_only() -> None:
    app = FastAPI()
    limiter = SlidingWindowLimiter(limit=2, window_seconds=60, clock=FakeClock())
    app.add_middleware(AdminRateLimitMiddleware, limiter=limiter)

    @app.get("/api/v1/admin/x")
    def admin_x() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/other")
    def other() -> dict[str, bool]:
        return {"ok": True}

    client = TestClient(app)
    codes = [client.get("/api/v1/admin/x").status_code for _ in range(3)]
    assert codes == [200, 200, 429]
    assert client.get("/api/v1/admin/x").headers["retry-after"] == "60"
    # Endpoint ngoài /admin không bị giới hạn dù gọi dồn dập (kiosk gửi khung hình liên tục)
    assert all(client.get("/other").status_code == 200 for _ in range(20))