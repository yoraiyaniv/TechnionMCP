"""Hosted server: a web page that issues a private connector URL + bookmarklet, and a remote MCP endpoint.

Env: TECHNION_MCP_SECRET_KEY (Fernet key: `python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"`),
TECHNION_MCP_DB (default users.db), TECHNION_MCP_PUBLIC_URL (e.g. https://mcp.example.com).
"""
import contextlib
import io
import json
import os
import zipfile
from pathlib import Path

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


SETUP_PAGE = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>CheeseFork for Claude</title>
<style>
 :root{--bg:#fafafa;--fg:#1d1d1f;--muted:#6b6b70;--card:#fff;--line:#e3e3e8;--accent:#f5b400;--ok:#0a7d33;--err:#b00020;--code:#f0f0f3}
 @media (prefers-color-scheme:dark){:root{--bg:#121214;--fg:#f2f2f7;--muted:#a0a0a8;--card:#1c1c1e;--line:#333338;--ok:#52d27a;--err:#ff6b6b;--code:#2c2c2e}}
 *{box-sizing:border-box} body{font:16px/1.55 system-ui,sans-serif;background:var(--bg);color:var(--fg);margin:0;padding:2rem 1rem}
 main{max-width:620px;margin:0 auto} h1{font-size:2rem;margin:.2rem 0} .lead{color:var(--muted);margin:0 0 1.5rem}
 .brand{font-size:2.5rem} a{color:inherit}
 .banner{background:var(--accent);color:#000;border-radius:12px;padding:.8rem 1rem;margin-bottom:1rem;font-weight:600}
 .step{display:grid;grid-template-columns:2.4rem 1fr;gap:0 .9rem;background:var(--card);border:1px solid var(--line);
       border-radius:14px;padding:1.1rem;margin:1rem 0;transition:opacity .2s}
 .step.locked{opacity:.45}
 .num{width:2.4rem;height:2.4rem;border-radius:50%;background:var(--line);display:grid;place-items:center;font-weight:700}
 .step.active .num{background:var(--accent);color:#000} .step.done .num{background:var(--ok);color:#fff}
 h2{font-size:1.1rem;margin:.35rem 0 .4rem} p{margin:.3rem 0} .muted{color:var(--muted)}
 ol{padding-left:1.2rem;margin:.5rem 0} li{margin:.25rem 0}
 button,.btn{display:inline-block;padding:.6rem 1.1rem;font-size:1rem;font-weight:600;border:0;border-radius:10px;cursor:pointer;
       background:var(--accent);color:#000;text-decoration:none;margin-right:.4rem;line-height:1.3}
 li .btn{margin-bottom:.2rem} button.ghost{background:var(--code);color:var(--fg)}
 button:disabled{opacity:.5;cursor:default}
 pre{white-space:pre-wrap;word-break:break-all;background:var(--code);padding:.7rem .9rem;border-radius:10px;margin:.6rem 0;font-size:.85rem}
 .ok{color:var(--ok)} .err{color:var(--err)} .row{display:flex;gap:.5rem;flex-wrap:wrap;margin-top:.6rem}
 footer{color:var(--muted);font-size:.85rem;margin-top:2rem}
</style>
<main>
<div class=brand>&#129472;</div>
<h1>CheeseFork for Claude</h1>
<p class=lead>Let Claude see and edit your CheeseFork schedule. Three quick steps, about a minute.</p>
<div class=banner id=welcome hidden>Extension installed! Next: connect your CheeseFork account.</div>

<section class="step active" id=s1>
 <div class=num id=n1>1</div>
 <div>
  <h2>Install the browser extension</h2>
  <p id=ext-status class=muted></p>
  <div id=ext-help>
   <ol>
    <li><a class=btn href="/extension.zip">Download the extension</a> and unzip it.</li>
    <li>In Chrome, open <b>chrome://extensions</b> and switch on <b>Developer mode</b> (top right).</li>
    <li>Click <b>Load unpacked</b> and pick the unzipped folder.</li>
   </ol>
   <p class=muted>This page will notice the extension on its own, no need to reload.</p>
  </div>
 </div>
</section>

<section class="step locked" id=s2>
 <div class=num id=n2>2</div>
 <div>
  <h2>Connect your CheeseFork account</h2>
  <p class=muted>Sign in at <a href="https://cheesefork.cf" target=_blank>cheesefork.cf</a>, then press the button.
  The extension passes your login to this server (stored encrypted) and brings back your private link.</p>
  <div class=row><button id=connect disabled>Connect</button></div>
  <p id=msg></p>
 </div>
</section>

<section class="step locked" id=s3>
 <div class=num id=n3>3</div>
 <div>
  <h2>Add it to Claude</h2>
  <div id=result hidden>
   <ol>
    <li>In Claude open <b>Settings &rarr; Connectors &rarr; Add custom connector</b>.</li>
    <li>Paste your private link. It works like a password, so keep it to yourself.
     <pre id=link></pre>
     <div class=row><button id=copy>Copy link</button></div></li>
    <li>Then ask Claude: &ldquo;show my CheeseFork schedule&rdquo;.</li>
   </ol>
   <p class=row><button id=del class=ghost>Disconnect and delete my data</button></p>
  </div>
  <p class=muted id=s3-wait>Your link will appear here after step 2.</p>
 </div>
</section>
<footer>Unofficial. Uses CheeseFork's own storage format, so it may break if the site changes.</footer>
</main>

<script>
const $ = (id) => document.getElementById(id);
const say = (t, cls) => { $("msg").textContent = t; $("msg").className = cls || ""; };
const hasExt = () => document.documentElement.dataset.cheeseforkExt === "1";
let url = null;
try { url = localStorage.getItem("connectorUrl"); } catch (e) {}
const welcome = new URLSearchParams(location.search).get("welcome");

function setStep(id, state) { $(id).className = "step " + state; }
function render() {
  const on = hasExt();
  $("ext-status").textContent = on ? "Extension detected." : "Extension not detected yet.";
  $("ext-status").className = on ? "ok" : "muted";
  $("ext-help").hidden = on;
  $("connect").disabled = !on;
  $("welcome").hidden = !(welcome && on);
  $("n1").textContent = on ? "\u2713" : "1";
  setStep("s1", on ? "done" : "active");
  setStep("s2", !on ? "locked" : url ? "done" : "active");
  $("n2").textContent = url ? "\u2713" : "2";
  setStep("s3", url ? "active" : "locked");
  $("result").hidden = !url; $("s3-wait").hidden = !!url;
  if (url) $("link").textContent = url;
}
function showLink(u) {
  url = u;
  try { localStorage.setItem("connectorUrl", u); } catch (e) {}
  say("Connected.", "ok"); render();
}
render();
if (url) {
  fetch("/api/status", {method: "POST", body: JSON.stringify({connector: url})}).then((r) => r.json()).then((d) => {
    if (!d.connected) { url = null; try { localStorage.removeItem("connectorUrl"); } catch (e) {} render(); }
  }).catch(() => {});
}
document.addEventListener("cheesefork-ext-ready", render);
const poll = setInterval(render, 500); setTimeout(() => clearInterval(poll), 30000);

$("connect").onclick = () => { say("Connecting\u2026"); window.postMessage({type: "cf-connect"}, location.origin); };
window.addEventListener("message", (e) => {
  if (e.source !== window || !e.data || e.data.type !== "cf-connect-result") return;
  if (e.data.ok) { showLink(e.data.connectorUrl); if (e.data.reused) say("Reconnected. Your link is unchanged.", "ok"); }
  else say(e.data.message, "err");
});
$("copy").onclick = async () => { await navigator.clipboard.writeText(url); $("copy").textContent = "Copied!"; setTimeout(() => $("copy").textContent = "Copy link", 1500); };
$("del").onclick = async () => {
  if (!confirm("Delete your login from this server and disconnect Claude?")) return;
  const r = await fetch("/delete", {method: "POST", body: new URLSearchParams({connector: url})});
  window.postMessage({type: "cf-forget"}, location.origin);
  try { localStorage.removeItem("connectorUrl"); } catch (e) {}
  url = null; render();
  say(r.ok ? "Deleted. Your login was removed from this server." : "Nothing to delete.", r.ok ? "ok" : "err");
};
</script>"""


async def home(request: Request) -> Response:
    return HTMLResponse(SETUP_PAGE)


async def extension_zip(request: Request) -> Response:
    """The extension, with this server's address filled in so it matches the page."""
    root = Path(os.environ.get("TECHNION_MCP_EXTENSION_DIR") or Path(__file__).resolve().parents[3] / "extension")
    if not root.is_dir():
        return Response("Extension files are not available on this server", 404)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(root.iterdir()):
            if f.is_file():
                data = f.read_bytes()
                if f.suffix in (".json", ".js"):
                    data = data.replace(b"http://localhost:8000", base_url(request).encode())
                z.writestr(f"cheesefork-extension/{f.name}", data)
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="cheesefork-extension.zip"'})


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
        store = request.app.state.store
        # First connect uses the one-time upload key; reconnecting uses the existing connector link.
        if "connector" in data:
            ok = store.save_token_for_connector(str(data["connector"]), creds)
        else:
            ok = store.save_token(str(data["key"]), creds)
    except (ValueError, KeyError):
        return JSONResponse({"error": "bad request"}, 400, cors)
    return JSONResponse({"ok": ok}, 200 if ok else 403, cors)


async def api_status(request: Request) -> Response:
    """Does this connector link still exist and have a login? (the link itself is the credential)"""
    try:
        connector = str(json.loads(await request.body())["connector"]).rstrip("/").rsplit("/", 1)[-1]
    except (ValueError, KeyError):
        return JSONResponse({"error": "bad request"}, 400)
    return JSONResponse({"connected": request.app.state.store.credentials_for(connector) is not None})


async def delete(request: Request) -> Response:
    form = await request.form()
    connector = str(form.get("connector", "")).rstrip("/").rsplit("/", 1)[-1]
    ok = request.app.state.store.delete(connector)
    return JSONResponse({"deleted": ok}, 200 if ok else 404)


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
            Route("/extension.zip", extension_zip),
            Route("/api/start", api_start, methods=["POST"]),
            Route("/api/token", api_token, methods=["POST", "OPTIONS"]),
            Route("/api/status", api_status, methods=["POST"]),
            Route("/delete", delete, methods=["POST"]),
        ],
        lifespan=lifespan,
    )
    web.state.store = store or make_store()
    return Router(web, mcp_app)


def main() -> None:
    import uvicorn

    uvicorn.run(create_app(), host=os.environ.get("HOST", "0.0.0.0"), port=int(os.environ.get("PORT", "8000")))
