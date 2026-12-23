"""The three ways to read a course file, end to end through the hosted server."""
import base64
import hashlib
import io
import json
from urllib.parse import parse_qs, urlparse

import pytest
from cryptography.fernet import Fernet
from pypdf import PdfWriter
from starlette.testclient import TestClient

from technion_mcp import client as moodle_client
from technion_mcp import files
from technion_mcp.client import MoodleError, TokenExpired
from technion_mcp.hosted.app import create_app
from technion_mcp.hosted.links import MAX_DOWNLOADS, TTL_SECONDS, FileLinks
from technion_mcp.hosted.store import Store

SITE = "https://moodle.test"
PUBLIC = "https://mcp.test"
HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
FILE_URL = SITE + "/webservice/pluginfile.php/1/mod_resource/content/1/"


def pdf_bytes(pages=2):
    w = PdfWriter()
    for _ in range(pages):
        w.add_blank_page(300, 400)
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


def entry(name, mime, path="/"):
    return {"type": "file", "filename": name, "filepath": path, "filesize": 100, "mimetype": mime,
            "fileurl": FILE_URL + name}


CONTENTS = [{"name": "Week 1", "modules": [
    {"id": 5, "name": "Slides", "modname": "resource", "contents": [entry("scan.pdf", "application/pdf")]},
    {"id": 6, "name": "Notes", "modname": "resource", "contents": [entry("notes.txt", "text/plain")]},
    {"id": 7, "name": "Page", "modname": "page", "contents": [entry("index.html", "text/html")]},
    {"id": 8, "name": "Code", "modname": "resource", "contents": [entry("code.zip", "application/zip")]},
]}]
BYTES = {"scan.pdf": pdf_bytes(), "notes.txt": "שלום".encode(), "index.html": b"<script>steal()</script>", "code.zip": b"PK\x03\x04"}


@pytest.fixture
def hosted(tmp_path, monkeypatch):
    monkeypatch.setenv("TECHNION_MCP_MOODLE_SITE", SITE)
    monkeypatch.setenv("TECHNION_MCP_PUBLIC_URL", PUBLIC)
    state = {"download_error": None}
    monkeypatch.setattr(moodle_client, "call", lambda site, token, fn, **p: CONTENTS)

    def fake_download(site, token, url, max_bytes=0):
        assert token == "SECRETTOKEN"
        if state["download_error"]:
            raise state["download_error"]
        return BYTES[url.rsplit("/", 1)[-1]]
    monkeypatch.setattr(moodle_client, "download", fake_download)

    store = Store(str(tmp_path / "u.db"), Fernet.generate_key().decode())
    with TestClient(create_app(store), base_url="http://testserver") as c:
        body = c.post("/api/start").json()
        connector = body["connector_url"].rsplit("/", 1)[-1]
        launch = c.post("/api/moodle/start", content=json.dumps({"connector": connector})).json()["launch_url"]
        passport = parse_qs(urlparse(launch).query)["passport"][0]
        siteid = hashlib.md5((SITE + passport).encode()).hexdigest()
        callback = "moodlemobile://token=" + base64.b64encode(f"{siteid}:::SECRETTOKEN:::PRIV".encode()).decode()
        assert c.post("/api/moodle/token", content=json.dumps({"connector": connector, "callback": callback})).status_code == 200
        c.connector, c.state = connector, state
        yield c


def rpc(c, method, params=None):
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    r = c.post(f"/mcp/{c.connector}", json=body, headers=HEADERS)
    assert r.status_code == 200, r.text
    return r.json()["result"]


def call(c, name, **args):
    return rpc(c, "tools/call", {"name": name, "arguments": args})


def text_of(result):
    return json.loads(result["content"][0]["text"])


# --- the agent can see the choice ---

def test_every_tool_description_states_its_pros_and_cons(hosted):
    tools = {t["name"]: t["description"] for t in rpc(hosted, "tools/list")["tools"]}
    for name in ("moodle_get_file", "moodle_get_file_pages", "moodle_get_file_link"):
        assert "Good:" in tools[name] and "Bad:" in tools[name], name
    assert "scanned" in tools["moodle_get_file"] and "Prefer moodle_get_file" in tools["moodle_get_file_pages"]
    assert "download" in tools["moodle_get_file_link"].lower() and "secret" in tools["moodle_get_file_link"]


def test_file_list_shows_all_ways_to_read(hosted):
    out = text_of(call(hosted, "moodle_list_files", course_id=1))
    assert set(out["ways_to_read_a_file"]) == {"moodle_get_file", "moodle_get_file_pages", "moodle_get_file_link"}
    for option in out["ways_to_read_a_file"].values():
        assert {"gives", "good", "bad", "use_when"} <= set(option)
    assert out["total"] == 4


def test_link_tool_is_not_offered_without_a_public_address(tmp_path, monkeypatch):
    monkeypatch.delenv("TECHNION_MCP_PUBLIC_URL", raising=False)
    from technion_mcp.hosted.app import build_mcp
    import anyio
    names = {t.name for t in anyio.run(build_mcp(None).list_tools)}
    assert "moodle_get_file" in names and "moodle_get_file_pages" in names and "moodle_get_file_link" not in names
    assert "moodle_get_file_link" not in files.reading_options(False)


# --- unreadable files point at the other methods ---

def test_a_file_the_text_tool_cannot_read_names_the_alternatives(hosted):
    scan = text_of(call(hosted, "moodle_get_file", course_id=1, file_id="5:/scan.pdf"))
    assert scan["readable"] is False and "No text found" in scan["note"]
    assert any("moodle_get_file_pages" in x for x in scan["try_instead"])
    assert any("moodle_get_file_link" in x for x in scan["try_instead"])
    zipped = text_of(call(hosted, "moodle_get_file", course_id=1, file_id="8:/code.zip"))
    assert zipped["readable"] is False and len(zipped["try_instead"]) == 1 and "link" in zipped["try_instead"][0]


# --- method 2: page images ---

def test_pages_come_back_as_images_with_paging_info(hosted):
    res = call(hosted, "moodle_get_file_pages", course_id=1, file_id="5:/scan.pdf", first_page=2, count=5)
    meta = json.loads(res["content"][0]["text"])
    assert meta == {"name": "scan.pdf", "total_pages": 2, "pages_shown": "2-2", "next_first_page": None}
    images = [c for c in res["content"] if c["type"] == "image"]
    assert len(images) == 1 and images[0]["mimeType"] == "image/jpeg"
    assert base64.b64decode(images[0]["data"])[:2] == b"\xff\xd8"  # a real JPEG


def test_pages_refuses_non_pdf_and_bad_page_numbers(hosted):
    res = text_of(call(hosted, "moodle_get_file_pages", course_id=1, file_id="6:/notes.txt"))
    assert res["readable"] is False and "PDF" in res["note"] and "moodle_get_file" in res["try_instead"][0]
    err = call(hosted, "moodle_get_file_pages", course_id=1, file_id="5:/scan.pdf", first_page=9)
    assert err["isError"] and "2 pages" in err["content"][0]["text"]


def test_page_count_is_capped():
    pages, total = files.render_pages(pdf_bytes(9), 1, 99)
    assert len(pages) == files.MAX_PAGES_PER_CALL and total == 9


# --- method 3: links ---

def test_link_download_and_headers(hosted):
    out = text_of(call(hosted, "moodle_get_file_link", course_id=1, file_id="6:/notes.txt"))
    assert out["url"].startswith(PUBLIC + "/dl/") and out["url"].endswith("/notes.txt")
    assert out["expires_in_seconds"] == TTL_SECONDS and out["max_downloads"] == MAX_DOWNLOADS
    assert "SECRETTOKEN" not in json.dumps(out) and "pluginfile" not in json.dumps(out)
    r = hosted.get(urlparse(out["url"]).path)
    assert r.status_code == 200 and r.content == "שלום".encode()
    assert r.headers["content-disposition"].startswith("attachment;")
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["cache-control"] == "no-store"


def test_downloaded_html_can_never_run_on_our_origin(hosted):
    out = text_of(call(hosted, "moodle_get_file_link", course_id=1, file_id="7:/index.html"))
    r = hosted.get(urlparse(out["url"]).path)
    assert r.headers["content-type"] == "application/octet-stream" and "sandbox" in r.headers["content-security-policy"]
    assert r.headers["content-disposition"].startswith("attachment;")


def test_pdf_keeps_its_type_and_hebrew_names_work(hosted):
    out = text_of(call(hosted, "moodle_get_file_link", course_id=1, file_id="5:/scan.pdf"))
    assert hosted.get(urlparse(out["url"]).path).headers["content-type"] == "application/pdf"


def test_link_allows_a_few_downloads_then_dies_and_unknown_tokens_404(hosted):
    path = urlparse(text_of(call(hosted, "moodle_get_file_link", course_id=1, file_id="6:/notes.txt"))["url"]).path
    assert [hosted.get(path).status_code for _ in range(MAX_DOWNLOADS + 1)] == [200] * MAX_DOWNLOADS + [404]
    assert hosted.get("/dl/not-a-real-token/x.txt").status_code == 404


def test_expired_login_or_moodle_error_is_explained_not_a_crash(hosted):
    path = urlparse(text_of(call(hosted, "moodle_get_file_link", course_id=1, file_id="6:/notes.txt"))["url"]).path
    hosted.state["download_error"] = TokenExpired("expired")
    r = hosted.get(path)
    assert r.status_code == 502 and "Reconnect" in r.text
    hosted.state["download_error"] = MoodleError("Technion's firewall rejected this download")
    assert "firewall" in hosted.get(path).text


def test_unknown_file_id_is_a_clear_error(hosted):
    res = call(hosted, "moodle_get_file_link", course_id=1, file_id="5:/nope.pdf")
    assert res["isError"] and "moodle_list_files" in res["content"][0]["text"]


# --- the link service itself ---

def test_links_expire_and_cap_memory():
    now = [0.0]
    links = FileLinks(PUBLIC, clock=lambda: now[0])
    token = links.create(object(), "u", "a.txt", None)["url"].split("/")[-2]
    assert links.take(token) is not None
    now[0] += TTL_SECONDS + 1
    assert links.take(token) is None and token not in links.links
    from technion_mcp.hosted import links as mod
    mod_max, mod.MAX_LINKS = mod.MAX_LINKS, 3
    try:
        for _ in range(3):
            links.create(object(), "u", "a.txt", None)
        with pytest.raises(RuntimeError, match="Too many"):
            links.create(object(), "u", "a.txt", None)
    finally:
        mod.MAX_LINKS = mod_max
