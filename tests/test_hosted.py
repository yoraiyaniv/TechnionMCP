import io
import zipfile

import pytest
from cryptography.fernet import Fernet
from starlette.testclient import TestClient

from technion_mcp.cheesefork import courses
from technion_mcp.hosted.app import create_app
from technion_mcp.hosted.store import Store

HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


@pytest.fixture
def client(tmp_path):
    store = Store(str(tmp_path / "u.db"), Fernet.generate_key().decode())
    with TestClient(create_app(store), base_url="http://testserver") as c:
        yield c, store


def onboard(c):
    body = c.post("/api/start").json()
    return body["connector_url"].rsplit("/", 1)[-1], body["upload_key"]


def rpc(c, connector, method, params=None, id=1):
    body = {"jsonrpc": "2.0", "id": id, "method": method, "params": params or {}}
    return c.post(f"/mcp/{connector}", json=body, headers=HEADERS)


def test_unconnected_link_is_rejected(client):
    c, _ = client
    connector, _key = onboard(c)
    assert rpc(c, connector, "tools/list").status_code == 404
    assert rpc(c, "bogus", "tools/list").status_code == 404


def test_token_upload_and_tool_call(client, monkeypatch):
    c, store = client
    connector, key = onboard(c)
    assert c.post("/api/token", content='{"key":"wrong","uid":"u","refreshToken":"r"}').status_code == 403
    r = c.post("/api/token", content=f'{{"key":"{key}","uid":"u1","refreshToken":"r1"}}')
    assert r.status_code == 200
    assert r.headers["access-control-allow-origin"] == "https://cheesefork.cf"
    assert store.credentials_for(connector).refresh_token == "r1"
    assert b"r1" not in open(store.db.execute("PRAGMA database_list").fetchone()[2], "rb").read()

    names = {t["name"] for t in rpc(c, connector, "tools/list").json()["result"]["tools"]}
    assert "cheesefork_get_schedule" in names and "cheesefork_add_course" in names

    monkeypatch.setattr(courses, "semesters", lambda: {"202601": {"start": "a", "end": "b"}})
    res = rpc(c, connector, "tools/call", {"name": "cheesefork_list_semesters", "arguments": {}}).json()
    assert "202601" in str(res["result"])


def test_delete(client):
    c, store = client
    connector, key = onboard(c)
    c.post("/api/token", content=f'{{"key":"{key}","uid":"u","refreshToken":"r"}}')
    assert c.post("/delete", data={"connector": f"https://x/mcp/{connector}"}).status_code == 200
    assert c.post("/delete", data={"connector": f"https://x/mcp/{connector}"}).status_code == 404
    assert store.credentials_for(connector) is None


def test_api_start_for_extension(client):
    c, store = client
    body = c.post("/api/start").json()
    connector = body["connector_url"].rsplit("/", 1)[-1]
    assert c.post("/api/token", content=f'{{"key":"{body["upload_key"]}","uid":"u","refreshToken":"r"}}').status_code == 200
    assert store.credentials_for(connector).uid == "u"


def test_setup_page_is_static_and_has_no_secrets(client):
    c, _ = client
    page = c.get("/").text
    assert "id=connect" in page and "/extension.zip" in page
    assert "/mcp/" not in page


def test_extension_zip_points_at_this_server(client):
    c, _ = client
    r = c.get("/extension.zip")
    assert r.headers["content-type"] == "application/zip"
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = z.namelist()
    assert "cheesefork-extension/manifest.json" in names and "cheesefork-extension/bridge.js" in names
    assert 'SERVER_URL = "http://testserver"' in z.read("cheesefork-extension/config.js").decode()
    assert "localhost:8000" not in z.read("cheesefork-extension/manifest.json").decode()


def test_reconnect_reuses_link_and_wrong_link_is_refused(client):
    c, store = client
    connector, key = onboard(c)
    c.post("/api/token", content=f'{{"key":"{key}","uid":"u","refreshToken":"old"}}')
    r = c.post("/api/token", content=f'{{"connector":"{connector}","uid":"u2","refreshToken":"new"}}')
    assert r.status_code == 200
    creds = store.credentials_for(connector)
    assert (creds.uid, creds.refresh_token) == ("u2", "new")
    assert c.post("/api/token", content='{"connector":"nope","uid":"u","refreshToken":"x"}').status_code == 403


def test_status_reflects_deletion(client):
    c, _ = client
    connector, key = onboard(c)
    c.post("/api/token", content=f'{{"key":"{key}","uid":"u","refreshToken":"r"}}')
    status = lambda: c.post("/api/status", content=f'{{"connector":"http://x/mcp/{connector}"}}').json()["connected"]
    assert status() is True
    c.post("/delete", data={"connector": connector})
    assert status() is False


# ---- Moodle ----
import base64
import hashlib
import json as _json
from urllib.parse import parse_qs, urlparse

from technion_mcp import client as moodle_client

SITE = "https://moodle.test"


@pytest.fixture(autouse=True)
def moodle_site(monkeypatch):
    monkeypatch.setenv("TECHNION_MCP_MOODLE_SITE", SITE)


def start_moodle(c):
    connector, key = onboard(c)
    launch = c.post("/api/moodle/start", content=_json.dumps({"connector": connector})).json()["launch_url"]
    return connector, key, launch, parse_qs(urlparse(launch).query)["passport"][0]


def callback_for(passport, token="SECRETTOKEN", site=SITE):
    siteid = hashlib.md5((site + passport).encode()).hexdigest()
    return "moodlemobile://token=" + base64.b64encode(f"{siteid}:::{token}:::PRIV".encode()).decode()


def post_token(c, connector, callback):
    return c.post("/api/moodle/token", content=_json.dumps({"connector": connector, "callback": callback}))


def test_moodle_start_rejects_unknown_link_and_junk(client):
    c, _ = client
    assert c.post("/api/moodle/start", content='{"connector":"nope"}').status_code == 403
    assert c.post("/api/moodle/start", content="not json").status_code == 400


def test_moodle_connect_status_and_tools(client, monkeypatch):
    c, store = client
    connector, key, launch, passport = start_moodle(c)
    assert launch.startswith(f"{SITE}/admin/tool/mobile/launch.php?")
    assert rpc(c, connector, "tools/list").status_code == 404  # nothing connected yet
    status = lambda: c.post("/api/status", content=_json.dumps({"connector": connector})).json()
    assert status() == {"connected": False, "cheesefork": False, "moodle": False}

    assert post_token(c, connector, callback_for(passport)).json() == {"ok": True}
    assert status() == {"connected": True, "cheesefork": False, "moodle": True}
    assert store.moodle_for(connector, SITE).token == "SECRETTOKEN"
    assert b"SECRETTOKEN" not in open(store.db.execute("PRAGMA database_list").fetchone()[2], "rb").read()
    assert post_token(c, connector, callback_for(passport)).status_code == 403  # passport is single use

    names = {t["name"] for t in rpc(c, connector, "tools/list").json()["result"]["tools"]}
    assert {"moodle_list_courses", "moodle_get_site_info", "cheesefork_get_schedule"} <= names

    seen = {}
    def fake_call(site, token, function, **params):
        seen.update(site=site, token=token, function=function)
        return {"fullname": "Test User", "userid": 7}
    monkeypatch.setattr(moodle_client, "call", fake_call)
    res = rpc(c, connector, "tools/call", {"name": "moodle_get_site_info", "arguments": {}}).json()
    assert "Test User" in str(res["result"])
    assert seen == {"site": SITE, "token": "SECRETTOKEN", "function": "core_webservice_get_site_info"}

    # CheeseFork can join the same link later.
    assert c.post("/api/token", content=_json.dumps({"connector": connector, "uid": "u", "refreshToken": "r"})).status_code == 200
    assert status() == {"connected": True, "cheesefork": True, "moodle": True}


def test_moodle_rejects_bad_callbacks(client):
    c, store = client
    connector, _, _, passport = start_moodle(c)
    assert post_token(c, connector, "https://moodle.test/launch.php").status_code == 400
    assert post_token(c, connector, callback_for("a-different-passport")).status_code == 400
    assert post_token(c, connector, callback_for(passport, site="https://evil.test")).status_code == 400
    assert post_token(c, "unknown", callback_for(passport)).status_code == 403
    assert store.moodle_for(connector, SITE) is None


def test_unconnected_service_fails_closed(client):
    c, _ = client
    # Moodle only: CheeseFork tools must error, not read the server's own credentials file.
    connector, _, _, passport = start_moodle(c)
    post_token(c, connector, callback_for(passport))
    res = rpc(c, connector, "tools/call", {"name": "cheesefork_get_schedule", "arguments": {"semester": "202601"}}).json()
    assert "CheeseFork is not connected" in str(res)

    # CheeseFork only: Moodle tools must error, not read the server's own token file.
    connector2, key2 = onboard(c)
    c.post("/api/token", content=f'{{"key":"{key2}","uid":"u","refreshToken":"r"}}')
    res = rpc(c, connector2, "tools/call", {"name": "moodle_get_site_info", "arguments": {}}).json()
    assert "Moodle is not connected" in str(res)


def test_extension_zip_includes_moodle_login(client):
    c, _ = client
    z = zipfile.ZipFile(io.BytesIO(c.get("/extension.zip").content))
    names = z.namelist()
    assert "cheesefork-extension/moodle.js" in names and "cheesefork-extension/background.js" in names
    assert "moodle26.technion.ac.il" in z.read("cheesefork-extension/manifest.json").decode()
    assert "connect-moodle" in c.get("/").text


def test_setup_page_explains_other_apps_without_exposing_a_link(client):
    c, _ = client
    page = c.get("/").text
    for expected in ("claude mcp add --transport http", "codex mcp add", "httpUrl", "mcpServers", "Developer mode", "Muse", "{{LINK}}"):
        assert expected in page
    assert "/mcp/" not in page  # the page is static and holds no one's link


def test_key_in_a_header_works_like_the_link(client, monkeypatch):
    """Apps with a 'website + key' form (e.g. Muse) send the key as a header to /mcp."""
    c, _ = client
    connector, key = onboard(c)
    c.post("/api/token", content=f'{{"key":"{key}","uid":"u","refreshToken":"r"}}')
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    base = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    for header in ({"Authorization": f"Bearer {connector}"}, {"Authorization": connector}, {"X-API-Key": connector}):
        r = c.post("/mcp", json=body, headers={**base, **header})
        assert r.status_code == 200, header
        assert "cheesefork_get_schedule" in {t["name"] for t in r.json()["result"]["tools"]}
    assert c.post(f"/mcp/{connector}", json=body, headers=base).status_code == 200  # the URL form still works

    for bad in ({}, {"Authorization": "Bearer nope"}, {"Authorization": "Bearer "}):
        r = c.post("/mcp", json=body, headers={**base, **bad})
        assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer", bad
    assert c.post("/mcp/nope", json=body, headers=base).status_code == 404  # unchanged for the URL form
    assert c.post("/mcpx", json=body, headers=base).status_code in (404, 405)  # not swallowed by the MCP route


def test_setup_page_has_the_verified_muse_recipe(client):
    c, _ = client
    page = c.get("/").text
    assert "{{ENDPOINT}}" in page and "{{KEY}}" in page
    assert "Authorization: Bearer" in page and "Do NOT put the key in the URL" in page  # header, not the URL path
    assert "improve its AI" in page  # the privacy warning from Meta's own dialog
    assert "/mcp/" not in page


def test_key_in_the_path_tolerates_client_url_quirks_but_not_wrong_keys(client, caplog):
    """A client that joins '/mcp/' and '/key', or pastes the key with stray whitespace, must still connect."""
    c, _ = client
    connector, key = onboard(c)
    c.post("/api/token", content=f'{{"key":"{key}","uid":"u","refreshToken":"r"}}')
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    h = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    for path in (f"/mcp/{connector}", f"/mcp/{connector}/", f"/mcp//{connector}", f"/mcp///{connector}//",
                 f"/mcp/{connector}%20", f"/mcp/{connector}%0A", f"/mcp/%20{connector}", f"/mcp/{connector}%0D%0A"):
        assert c.post(path, json=body, headers=h).status_code == 200, path

    # Still exact otherwise: an altered key, a truncated key, and an extra segment glued on are all rejected.
    for path in (f"/mcp/{connector}x", f"/mcp/{connector[:-1]}", f"/mcp/x{connector}", "/mcp/%20", "/mcp//"):
        assert c.post(path, json=body, headers=h).status_code in (404, 401), path

    # Rejections are logged by shape only: never the key's real characters.
    caplog.clear()
    with caplog.at_level("WARNING", logger="technion_mcp.hosted"):
        c.post(f"/mcp//{connector[:-1]}x ", json=body, headers=h)
    text = " ".join(r.getMessage() for r in caplog.records)
    expected_shape = "/xxx//" + "x" * len(connector) + " "  # the key's letters are masked; the double slash and space stay visible
    assert f"unknown key via path, shape {expected_shape!r}" in text
    assert connector[:8] not in text and connector[-8:] not in text
