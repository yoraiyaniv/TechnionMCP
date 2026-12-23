import io
import json
import zipfile

import httpx
import pytest
from mcp.server.fastmcp import FastMCP
from pypdf import PdfWriter

from technion_mcp import client, files, moodle_tools
from technion_mcp.client import MoodleError, TokenExpired

SITE = "https://m.test"
URL = SITE + "/webservice/pluginfile.php/1/mod_resource/content/3/a.txt"


def serve(monkeypatch, body: bytes, status=200, headers=None, seen=None):
    def handler(request):
        if seen is not None:
            seen.append(request)
        return httpx.Response(status, content=body, headers=headers or {})
    monkeypatch.setattr(client, "_http", httpx.Client(transport=httpx.MockTransport(handler)))


# --- download safety and Moodle's habit of reporting errors as a normal 200 ---

def test_download_sends_token_and_returns_bytes(monkeypatch):
    seen = []
    serve(monkeypatch, b"hello", seen=seen)
    assert client.download(SITE, "TOK", URL) == b"hello"
    assert seen[0].method == "POST" and b"token=TOK" in seen[0].content
    assert "TOK" not in str(seen[0].url)  # never in the URL, which is what gets logged


@pytest.mark.parametrize("url", [
    "https://evil.test/webservice/pluginfile.php/1/a.txt",      # another host would receive the token
    SITE + "/admin/tool/mobile/launch.php",                      # not a file endpoint
    "http://m.test/webservice/pluginfile.php/1/a.txt",           # downgraded scheme
])
def test_download_refuses_addresses_off_the_site(monkeypatch, url):
    serve(monkeypatch, b"x")
    with pytest.raises(MoodleError, match="Refusing"):
        client.download(SITE, "TOK", url)


def test_download_error_bodies_with_status_200(monkeypatch):
    serve(monkeypatch, json.dumps({"error": "x", "errorcode": "invalidtoken"}).encode())
    with pytest.raises(TokenExpired):
        client.download(SITE, "TOK", URL)
    serve(monkeypatch, json.dumps({"error": "x", "errorcode": "nopermissiontoview"}).encode())
    with pytest.raises(MoodleError, match="nopermissiontoview"):
        client.download(SITE, "TOK", URL)
    serve(monkeypatch, b"<html><head><title>Request Rejected</title></head>...")
    with pytest.raises(MoodleError, match="firewall"):
        client.download(SITE, "TOK", URL)


def test_a_json_file_that_is_not_an_error_is_returned(monkeypatch):
    serve(monkeypatch, b'{"name": "data", "error": 0}')
    assert client.download(SITE, "TOK", URL) == b'{"name": "data", "error": 0}'


def test_download_size_limit_and_http_errors(monkeypatch):
    serve(monkeypatch, b"x" * 50)
    with pytest.raises(MoodleError, match="larger than"):
        client.download(SITE, "TOK", URL, max_bytes=10)
    serve(monkeypatch, b"nope", status=404)
    with pytest.raises(MoodleError, match="404"):
        client.download(SITE, "TOK", URL)


def test_redirects_are_not_followed_so_the_token_stays_home(monkeypatch):
    serve(monkeypatch, b"", status=302, headers={"location": "https://evil.test/"})
    with pytest.raises(MoodleError, match="302"):
        client.download(SITE, "TOK", URL)


def test_network_errors_do_not_leak_the_token(monkeypatch):
    def boom(request):
        raise httpx.ConnectError(f"failed for {request.url}")
    monkeypatch.setattr(client, "_http", httpx.Client(transport=httpx.MockTransport(boom)))
    with pytest.raises(MoodleError) as e:
        client.download(SITE, "SECRETTOKEN", URL)
    assert "SECRETTOKEN" not in str(e.value) and "SECRETTOKEN" not in repr(e.value.__cause__)


# --- listing ---

def f(name, path="/", **kw):
    return {"type": "file", "filename": name, "filepath": path, "filesize": 10, "mimetype": "text/plain",
            "fileurl": URL, **kw}


SECTIONS = [
    {"name": "Week 1", "modules": [
        {"id": 5, "name": "Slides", "modname": "resource", "contents": [f("a.txt")]},
        {"id": 6, "name": "Page", "modname": "page", "contents": [f("index.html", mimetype="text/html")]},
    ]},
    {"name": "Week 2", "modules": [
        {"id": 7, "name": "Folder", "modname": "folder", "contents": [f("index.html", "/sub/"), f("b.txt", "/sub/")]},
        {"id": 8, "name": "Link", "modname": "url", "contents": [{"type": "url", "filename": "x", "fileurl": "http://x"}]},
        {"id": 9, "name": "Forum", "modname": "forum"},
    ]},
]


def test_listing_ids_are_unique_even_when_names_repeat():
    out = files.list_files(SECTIONS)
    ids = [x["file_id"] for x in out["files"]]
    assert out["total"] == 4 and len(set(ids)) == 4  # two index.html files, links and forums are skipped
    assert "6:/index.html" in ids and "7:/sub/index.html" in ids
    assert all("fileurl" not in x and "http" not in json.dumps(x) for x in out["files"])  # no token-bearing URL


def test_search_and_limit():
    assert [x["name"] for x in files.list_files(SECTIONS, "week 2")["files"]] == ["index.html", "b.txt"]
    assert files.list_files(SECTIONS, "SLIDES")["total"] == 1
    out = files.list_files(SECTIONS, limit=2)
    assert len(out["files"]) == 2 and out["total"] == 4 and "Showing 2 of 4" in out["note"]


# --- extraction ---

def make_pdf(pages):
    w = PdfWriter()
    for _ in range(pages):
        w.add_blank_page(100, 100)
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


def make_zip(parts: dict) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, body in parts.items():
            z.writestr(name, body)
    return out.getvalue()


W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"


def test_docx_and_pptx_text():
    docx = make_zip({"word/document.xml": f'<w:document xmlns:w="{W}"><w:body><w:p><w:r><w:t>Hello </w:t></w:r>'
                     f'<w:r><w:t>world</w:t></w:r></w:p><w:p><w:r><w:t>שלום</w:t></w:r></w:p></w:body></w:document>'})
    assert files.read_window(docx, "n.docx", None)["text"].strip() == "Hello world\nשלום"
    slide = lambda t: f'<p:sld xmlns:p="p" xmlns:a="{A}"><a:p><a:r><a:t>{t}</a:t></a:r></a:p></p:sld>'
    pptx = make_zip({"ppt/slides/slide10.xml": slide("ten"), "ppt/slides/slide2.xml": slide("two")})
    text = files.read_window(pptx, "n.pptx", None)["text"]
    assert text.index("two") < text.index("ten") and "--- slide 1 ---" in text  # numeric, not alphabetical, order


def test_html_text_and_hebrew_legacy_encoding():
    page = b"<html><style>p{}</style><body><h1>Title</h1><p>a &amp; b</p><script>x()</script></body></html>"
    assert files.read_window(page, "index.html", "text/html")["text"].split() == ["Title", "a", "&", "b"]
    assert files.read_window("שלום".encode("cp1255"), "old.txt", "text/plain")["text"].strip() == "שלום"


def test_blank_pdf_says_there_is_no_text_layer():
    with pytest.raises(files.Unreadable, match="No text found"):
        files.read_window(make_pdf(2), "scan.pdf", "application/pdf")


def test_damaged_and_unsupported_files_give_clear_reasons():
    with pytest.raises(files.Unreadable, match="could not be read"):
        files.read_window(b"%PDF-garbage", "a.pdf", "application/pdf")
    with pytest.raises(files.Unreadable, match="damaged"):
        files.read_window(b"not a zip", "a.docx", None)
    with pytest.raises(files.Unreadable, match="not supported"):
        files.read_window(b"\x00\x01", "a.xlsx", "application/vnd.ms-excel")


def test_long_text_is_read_in_pieces():
    data = ("0123456789" * 7000).encode()  # 70,000 characters
    a = files.read_window(data, "a.txt", "text/plain")
    assert len(a["text"]) == files.MAX_CHARS and a["next_offset"] == files.MAX_CHARS
    b = files.read_window(data, "a.txt", "text/plain", a["next_offset"])
    c = files.read_window(data, "a.txt", "text/plain", b["next_offset"])
    assert c["next_offset"] is None and (a["text"] + b["text"] + c["text"]).strip() == data.decode()


# --- the tool, end to end with a fake client ---

class Fake:
    def __init__(self, data):
        self.data = data

    def call(self, function, **p):
        assert function == "core_course_get_contents" and p["courseid"] == 1
        return SECTIONS

    def download(self, url):
        if isinstance(self.data, Exception):
            raise self.data
        return self.data


def tool(name, fake, **args):
    mcp = FastMCP("t")
    moodle_tools.register(mcp)
    token = moodle_tools.current_client.set(fake)
    try:
        return mcp._tool_manager.get_tool(name).fn(**args)
    finally:
        moodle_tools.current_client.reset(token)


def test_get_file_reads_text_and_hides_the_url():
    out = tool("moodle_get_file", Fake(b"lecture notes"), course_id=1, file_id="5:/a.txt")
    assert out["text"].strip() == "lecture notes" and out["name"] == "a.txt" and out["next_offset"] is None
    assert "fileurl" not in out and "token" not in json.dumps(out).lower()


def test_get_file_explains_unreadable_files_instead_of_failing():
    out = tool("moodle_get_file", Fake(b"<html><body></body></html>"), course_id=1, file_id="6:/index.html")
    assert out["readable"] is False and "No text found" in out["note"] and out["name"] == "index.html"


def test_get_file_unknown_id_and_expired_login():
    with pytest.raises(ValueError, match="moodle_list_files"):
        tool("moodle_get_file", Fake(b""), course_id=1, file_id="5:/nope.txt")
    with pytest.raises(TokenExpired):
        tool("moodle_get_file", Fake(TokenExpired("expired")), course_id=1, file_id="5:/a.txt")


def test_list_tool_returns_total_and_files():
    out = tool("moodle_list_files", Fake(b""), course_id=1, search="b.txt")
    assert out["total"] == 1 and out["files"][0]["file_id"] == "7:/sub/b.txt"
