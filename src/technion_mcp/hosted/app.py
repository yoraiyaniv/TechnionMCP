"""Hosted server: a web page that issues a private connector URL + bookmarklet, and a remote MCP endpoint.

Env: TECHNION_MCP_SECRET_KEY (Fernet key: `python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"`),
TECHNION_MCP_DB (default users.db), TECHNION_MCP_PUBLIC_URL (e.g. https://mcp.example.com).
"""
import contextlib
import html
import json
import os

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Route

from ..cheesefork import service
from ..cheesefork.auth import Credentials, TokenSource
from ..cheesefork.firestore import SemesterDoc
from ..cheesefork.tools import register
from .store import Store

CHEESEFORK_ORIGIN = "https://cheesefork.cf"

def build_mcp() -> FastMCP:
    mcp = FastMCP(
        "cheesefork",
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    register(mcp)
    return mcp


def make_store() -> Store:
    return Store(os.environ.get("TECHNION_MCP_DB", "users.db"), os.environ["TECHNION_MCP_SECRET_KEY"])


def base_url(request: Request) -> str:
    return os.environ.get("TECHNION_MCP_PUBLIC_URL") or str(request.base_url).rstrip("/")


def bookmarklet(base: str, upload_key: str) -> str:
    js = (
        "(async()=>{try{"
        "if(location.origin!=='https://cheesefork.cf'){alert('Open https://cheesefork.cf, sign in, then click this bookmark there.');return}"
        "let created=false;"
        "const db=await new Promise((r,j)=>{const q=indexedDB.open('firebaseLocalStorageDb');q.onupgradeneeded=()=>{created=true};q.onsuccess=()=>r(q.result);q.onerror=()=>j(q.error)});"
        "if(created||!db.objectStoreNames.contains('firebaseLocalStorage')){db.close();if(created)indexedDB.deleteDatabase('firebaseLocalStorageDb');alert('Not signed in to CheeseFork. Sign in, then click again.');return}"
        "const all=await new Promise((r,j)=>{const q=db.transaction('firebaseLocalStorage').objectStore('firebaseLocalStorage').getAll();q.onsuccess=()=>r(q.result);q.onerror=()=>j(q.error)});"
        "const u=all.map(x=>x.value).find(v=>v&&v.uid&&v.stsTokenManager);"
        "if(!u){alert('Not signed in to CheeseFork. Sign in, then click again.');return}"
        f"const r=await fetch('{base}/api/token',{{method:'POST',body:JSON.stringify({{key:'{upload_key}',uid:u.uid,refreshToken:u.stsTokenManager.refreshToken}})}});"
        "alert(r.ok?'Connected! You can go back to Claude.':'Failed: '+r.status)"
        "}catch(e){alert('Failed: '+e.message)}})()"
    )
    return "javascript:" + js


PAGE = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>CheeseFork for Claude</title>
<body style="font-family:system-ui;max-width:640px;margin:2rem auto;padding:0 1rem">%s</body>"""


async def home(request: Request) -> Response:
    return HTMLResponse(PAGE % """<h1>CheeseFork for Claude</h1>
<p>Let Claude see and edit your CheeseFork schedule. Nothing to install.</p>
<p><b>What this stores:</b> a login token for your CheeseFork account, encrypted. Anyone with your
connector link can use it, so keep the link private. You can delete everything below at any time.</p>
<form method=post action=/start><button>Get started</button></form>
<h3>Delete my data</h3>
<form method=post action=/delete><input name=connector placeholder="your connector link" size=50>
<button>Delete</button></form>""")


async def start(request: Request) -> Response:
    store: Store = request.app.state.store
    connector, upload = store.create_user()
    base = base_url(request)
    link = f"{base}/mcp/{connector}"
    bm = html.escape(bookmarklet(base, upload), quote=True)
    return HTMLResponse(PAGE % f"""<h1>Set up in 3 steps</h1>
<p><b>Save this page's link now</b> (bookmark it). It is shown only once.</p>

<h2>Step 1: Add the button to your browser</h2>
<ol>
<li>Show your bookmarks bar: press <b>Ctrl+Shift+B</b> (Windows) or <b>Cmd+Shift+B</b> (Mac).</li>
<li>Drag this button up to the bookmarks bar and let go:<br><br>
<a href="{bm}" style="padding:.5rem 1rem;background:#f5b400;color:#000;border-radius:6px;text-decoration:none;font-weight:600"
 onclick="alert('Do not click here. Drag this button to your bookmarks bar instead.');return false">Connect CheeseFork</a></li>
</ol>

<h2>Step 2: Connect your CheeseFork account</h2>
<ol>
<li>Open <a href="{CHEESEFORK_ORIGIN}" target=_blank>cheesefork.cf</a> and sign in as you normally do.</li>
<li>While you are on cheesefork.cf, click <b>Connect CheeseFork</b> in your bookmarks bar.</li>
<li>You should see "Connected!". If you see another message, follow what it says.</li>
</ol>

<h2>Step 3: Add it to Claude</h2>
<ol>
<li>In Claude, go to <b>Settings → Connectors → Add custom connector</b>.</li>
<li>Paste this link (it is private, like a password; do not share it):
<pre style="white-space:pre-wrap;word-break:break-all;background:#eee;padding:.75rem">{html.escape(link)}</pre></li>
<li>Ask Claude, for example: "show my CheeseFork schedule".</li>
</ol>""")


async def api_start(request: Request) -> Response:
    """Used by the browser extension: create a user and return its connector link + upload key."""
    connector, upload = request.app.state.store.create_user()
    return JSONResponse({"connector_url": f"{base_url(request)}/mcp/{connector}", "upload_key": upload})


async def api_token(request: Request) -> Response:
    cors = {"Access-Control-Allow-Origin": CHEESEFORK_ORIGIN, "Access-Control-Allow-Headers": "content-type",
            "Access-Control-Allow-Private-Network": "true"}
    if request.method == "OPTIONS":
        return Response(status_code=204, headers=cors)
    try:
        data = json.loads(await request.body())
        creds = Credentials(str(data["uid"]), str(data["refreshToken"]))
        ok = request.app.state.store.save_token(str(data["key"]), creds)
    except (ValueError, KeyError):
        return JSONResponse({"error": "bad request"}, 400, cors)
    return JSONResponse({"ok": ok}, 200 if ok else 403, cors)


async def delete(request: Request) -> Response:
    form = await request.form()
    connector = str(form.get("connector", "")).rstrip("/").rsplit("/", 1)[-1]
    ok = request.app.state.store.delete(connector)
    return HTMLResponse(PAGE % ("Deleted." if ok else "Not found."))


class Router:
    """Routes /mcp/<secret> to the MCP app with that user's CheeseFork doc in context."""

    def __init__(self, web: Starlette, mcp_app):
        self.web = web
        self.mcp_app = mcp_app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan" or not scope["path"].startswith("/mcp/"):
            return await self.web(scope, receive, send)
        secret = scope["path"].split("/")[2]
        store: Store = self.web.state.store
        creds = store.credentials_for(secret)
        if not creds:
            return await Response("Unknown or not connected", 404)(scope, receive, send)
        tokens = TokenSource(creds, on_refresh=lambda c: store.update_refresh(secret, c))
        reset = service.current_doc.set(SemesterDoc(tokens, creds.uid))
        try:
            await self.mcp_app(dict(scope, path="/mcp"), receive, send)
        finally:
            service.current_doc.reset(reset)


def create_app(store: Store | None = None) -> Router:
    mcp = build_mcp()
    mcp_app = mcp.streamable_http_app()

    @contextlib.asynccontextmanager
    async def lifespan(app):
        async with mcp.session_manager.run():
            yield

    web = Starlette(
        routes=[
            Route("/", home),
            Route("/start", start, methods=["POST"]),
            Route("/api/start", api_start, methods=["POST"]),
            Route("/api/token", api_token, methods=["POST", "OPTIONS"]),
            Route("/delete", delete, methods=["POST"]),
        ],
        lifespan=lifespan,
    )
    web.state.store = store or make_store()
    return Router(web, mcp_app)


def main() -> None:
    import uvicorn

    uvicorn.run(create_app(), host=os.environ.get("HOST", "0.0.0.0"), port=int(os.environ.get("PORT", "8000")))
