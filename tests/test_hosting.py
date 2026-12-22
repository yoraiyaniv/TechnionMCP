import pytest
from cryptography.fernet import Fernet
from starlette.testclient import TestClient

from technion_mcp.hosted import app as hosted_app
from technion_mcp.hosted.app import create_app
from technion_mcp.hosted.ratelimit import RateLimiter
from technion_mcp.hosted.store import Store


@pytest.fixture
def client(tmp_path):
    store = Store(str(tmp_path / "u.db"), Fernet.generate_key().decode())
    with TestClient(create_app(store), base_url="http://testserver") as c:
        yield c


def test_healthz(client):
    r = client.get("/healthz")
    assert r.status_code == 200 and r.json() == {"ok": True}


def test_rate_limiter_window_and_keys():
    now = [0.0]
    rl = RateLimiter(2, 10, clock=lambda: now[0])
    assert rl.allow("a") and rl.allow("a") and not rl.allow("a")
    assert rl.allow("b")  # other addresses are unaffected
    now[0] = 11
    assert rl.allow("a")  # the window slid


def test_rate_limiter_forgets_idle_addresses():
    now = [0.0]
    rl = RateLimiter(1, 10, clock=lambda: now[0])
    for i in range(10_005):
        rl.allow(f"ip{i}")
    now[0] = 100
    rl.allow("new")
    assert len(rl.hits) < 100


def test_start_and_moodle_endpoints_are_rate_limited(client):
    limits = client.app.web.state.limits
    limits["start"], limits["moodle"] = RateLimiter(2, 3600), RateLimiter(2, 3600)
    assert [client.post("/api/start").status_code for _ in range(3)] == [200, 200, 429]
    assert client.post("/api/start").headers["retry-after"] == "3600"
    body = '{"connector":"x"}'
    codes = [client.post("/api/moodle/start", content=body).status_code for _ in range(3)]
    assert codes == [403, 403, 429]  # unknown link twice, then limited
    assert client.post("/api/moodle/token", content='{"connector":"x","callback":"y"}').status_code == 429


def test_server_starts_without_access_log(monkeypatch, tmp_path):
    """The request path /mcp/<secret> is the user's private link, so it must never reach an access log."""
    import uvicorn

    monkeypatch.setenv("TECHNION_MCP_SECRET_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("TECHNION_MCP_DB", str(tmp_path / "u.db"))
    seen = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: seen.update(kw))
    hosted_app.main()
    assert seen["access_log"] is False
