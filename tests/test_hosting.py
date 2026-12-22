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


def test_slow_tool_calls_do_not_block_other_requests(tmp_path, monkeypatch):
    """Tools call Moodle/CheeseFork with blocking I/O; one slow call must not stall the server or the health check."""
    import base64, hashlib, json, socket, threading, time, urllib.parse, urllib.request
    import uvicorn
    from technion_mcp import client as moodle_client

    monkeypatch.setenv("TECHNION_MCP_MOODLE_SITE", "https://moodle.test")
    monkeypatch.setattr(moodle_client, "call", lambda *a, **k: (time.sleep(1.5), {"userid": 1})[1])
    sock = socket.socket(); sock.bind(("127.0.0.1", 0)); port = sock.getsockname()[1]; sock.close()
    store = Store(str(tmp_path / "u.db"), Fernet.generate_key().decode())
    server = uvicorn.Server(uvicorn.Config(create_app(store), host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    for _ in range(50):
        try:
            urllib.request.urlopen(base + "/healthz", timeout=1); break
        except OSError:
            time.sleep(0.1)

    def post(path, body, headers=None):
        req = urllib.request.Request(base + path, data=json.dumps(body).encode(), headers=headers or {})
        return json.load(urllib.request.urlopen(req, timeout=30))

    try:
        connector = post("/api/start", {})["connector_url"].rsplit("/", 1)[-1]
        passport = urllib.parse.parse_qs(urllib.parse.urlparse(post("/api/moodle/start", {"connector": connector})["launch_url"]).query)["passport"][0]
        siteid = hashlib.md5(("https://moodle.test" + passport).encode()).hexdigest()
        post("/api/moodle/token", {"connector": connector, "callback": "moodlemobile://token=" + base64.b64encode(f"{siteid}:::T:::P".encode()).decode()})
        headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
        call = lambda: post(f"/mcp/{connector}", {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                                  "params": {"name": "moodle_get_site_info", "arguments": {}}}, headers)
        started = time.time()
        threads = [threading.Thread(target=call) for _ in range(4)]
        [t.start() for t in threads]
        time.sleep(0.4)
        t0 = time.time(); urllib.request.urlopen(base + "/healthz", timeout=30).read(); health_s = time.time() - t0
        [t.join() for t in threads]
        total_s = time.time() - started
        assert health_s < 0.5, f"/healthz took {health_s:.1f}s while tool calls were running"
        assert total_s < 4.0, f"4 concurrent 1.5s calls took {total_s:.1f}s (they ran one after another)"
    finally:
        server.should_exit = True


def test_expired_token_message_works_for_hosted_users(monkeypatch):
    from technion_mcp import client as moodle_client
    import httpx
    body = {"exception": "moodle_exception", "errorcode": "invalidtoken", "message": "x"}
    monkeypatch.setattr(moodle_client._http, "post", lambda *a, **k: httpx.Response(200, json=body, request=httpx.Request("POST", "http://x")))
    with pytest.raises(moodle_client.TokenExpired, match="extension or on the setup page"):
        moodle_client.call("https://m.x", "t", "core_webservice_get_site_info")


def test_threaded_tools_keep_their_schemas_and_arguments(client, monkeypatch):
    import base64, hashlib, json as _json
    from urllib.parse import parse_qs, urlparse
    from technion_mcp import client as moodle_client

    monkeypatch.setenv("TECHNION_MCP_MOODLE_SITE", "https://moodle.test")
    acct = client.post("/api/start").json()
    connector = acct["connector_url"].rsplit("/", 1)[-1]
    passport = parse_qs(urlparse(client.post("/api/moodle/start", content=_json.dumps({"connector": connector})).json()["launch_url"]).query)["passport"][0]
    siteid = hashlib.md5(("https://moodle.test" + passport).encode()).hexdigest()
    cb = "moodlemobile://token=" + base64.b64encode(f"{siteid}:::T:::P".encode()).decode()
    client.post("/api/moodle/token", content=_json.dumps({"connector": connector, "callback": cb}))
    h = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    rpc = lambda method, params=None: client.post(f"/mcp/{connector}", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}, headers=h).json()
    tools = {t["name"]: t for t in rpc("tools/list")["result"]["tools"]}
    assert tools["moodle_get_course_contents"]["inputSchema"]["required"] == ["course_id"]
    assert "semester" in tools["cheesefork_get_schedule"]["inputSchema"]["properties"]
    assert tools["moodle_list_courses"]["description"].startswith("List the Moodle courses")
    seen = {}
    monkeypatch.setattr(moodle_client, "call", lambda site, token, fn, **p: seen.update(fn=fn, **p) or [])
    rpc("tools/call", {"name": "moodle_get_course_contents", "arguments": {"course_id": 42}})
    assert seen == {"fn": "core_course_get_contents", "courseid": 42}


def test_container_user_has_a_home_directory():
    """CheeseFork caches its course catalog under ~/.cache, so the non-root container user needs a writable home.
    Without it every cheesefork_* tool fails with 'Permission denied: /home/app' (seen on the first real deploy)."""
    from pathlib import Path
    dockerfile = (Path(__file__).parent.parent / "Dockerfile").read_text()
    useradd = next(line for line in dockerfile.splitlines() if "useradd" in line)
    assert "--create-home" in useradd and "--no-create-home" not in useradd
