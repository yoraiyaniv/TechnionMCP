import re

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
    page = c.post("/start").text
    connector = re.search(r"/mcp/([\w-]+)", page).group(1)
    key = re.search(r"key:'([\w-]+)'", page.replace("&#x27;", "'")).group(1)
    return connector, key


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
    assert "Deleted" in c.post("/delete", data={"connector": f"https://x/mcp/{connector}"}).text
    assert store.credentials_for(connector) is None


def test_api_start_for_extension(client):
    c, store = client
    body = c.post("/api/start").json()
    connector = body["connector_url"].rsplit("/", 1)[-1]
    assert c.post("/api/token", content=f'{{"key":"{body["upload_key"]}","uid":"u","refreshToken":"r"}}').status_code == 200
    assert store.credentials_for(connector).uid == "u"
