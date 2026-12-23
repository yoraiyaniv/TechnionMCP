"""Hosted server: a web page that issues a private connector URL + bookmarklet, and a remote MCP endpoint.

Env: TECHNION_MCP_SECRET_KEY (Fernet key: `python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"`),
TECHNION_MCP_DB (default users.db), TECHNION_MCP_PUBLIC_URL (e.g. https://mcp.example.com).
"""
import contextlib
import io
import json
import logging
import os
import mimetypes
import re
import zipfile
from pathlib import Path
from urllib.parse import quote

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
import anyio
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Route

from .. import auth as moodle_auth
from ..cheesefork import service
from ..cheesefork.auth import Credentials, TokenSource
from ..cheesefork.firestore import SemesterDoc
from ..cheesefork.tools import register
from ..client import MoodleClient, MoodleError, TokenExpired
from ..moodle_tools import NotConnected, current_client
from ..moodle_tools import register as register_moodle
from ..threaded import in_thread
from .links import FileLinks
from .ratelimit import RateLimiter
from .store import Store

CHEESEFORK_ORIGIN = "https://cheesefork.cf"
log = logging.getLogger("technion_mcp.hosted")


def moodle_site() -> str:
    return os.environ.get("TECHNION_MCP_MOODLE_SITE", "https://moodle26.technion.ac.il").rstrip("/")


class CheeseForkNotConnected:
    """Stand-in for a user without CheeseFork, so tools never fall back to the server's own credentials."""

    def __getattr__(self, name):
        raise RuntimeError("CheeseFork is not connected for this link. Open the extension and click Connect CheeseFork.")


def build_mcp(file_links: FileLinks | None = None) -> FastMCP:
    mcp = FastMCP(
        "technion",
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    # The tools make blocking network calls (Moodle, CheeseFork). Run each in a worker thread, otherwise one slow
    # call stalls every other user and the health check.
    add_tool = mcp.tool
    mcp.tool = lambda *a, **k: (lambda fn: add_tool(*a, **k)(in_thread(fn)))
    register(mcp)
    register_moodle(mcp, file_links)
    return mcp


def make_store() -> Store:
    return Store(os.environ.get("TECHNION_MCP_DB", "users.db"), os.environ["TECHNION_MCP_SECRET_KEY"])


def base_url(request: Request) -> str:
    return os.environ.get("TECHNION_MCP_PUBLIC_URL") or str(request.base_url).rstrip("/")


SETUP_PAGE = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Technion for Claude</title>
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
 .acct{border-top:1px solid var(--line);margin-top:.9rem;padding-top:.7rem}
 details{margin-top:1rem;border-top:1px solid var(--line);padding-top:.7rem} summary{cursor:pointer;font-weight:600}
 details h3{font-size:1rem;margin:1.1rem 0 .2rem} .snip{user-select:all}
</style>
<main>
<div class=brand><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128" width="48" height="48" aria-hidden="true"><rect width="128" height="128" rx="28" fill="#1f3a5f"/><path d="M30 36h68v18H73v46H55V54H30z" fill="#fff"/><circle cx="98" cy="98" r="9" fill="#f5b400"/></svg></div>
<h1>Technion for Claude</h1>
<p class=lead>Let Claude see your Moodle courses and edit your CheeseFork schedule. Three quick steps, about a minute.</p>
<div class=banner id=welcome hidden>Extension installed! Next: connect your accounts.</div>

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
  <h2>Connect your accounts</h2>
  <p class=muted>Connect one or both. The extension passes your logins to this server (stored encrypted) and brings back your private link.</p>
  <div class=acct>
   <b>Moodle</b> <span id=moodle-state class=muted></span>
   <p class=muted>A Technion login tab opens and closes by itself once you are connected.</p>
   <div class=row><button id=connect-moodle disabled>Connect Moodle</button></div>
  </div>
  <div class=acct>
   <b>CheeseFork</b> <span id=cf-state class=muted></span>
   <p class=muted>Sign in at <a href="https://cheesefork.cf" target=_blank>cheesefork.cf</a> first, then press the button.</p>
   <div class=row><button id=connect disabled>Connect CheeseFork</button></div>
  </div>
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
    <li>Then ask Claude, for example: &ldquo;list my Moodle courses&rdquo; or &ldquo;show my CheeseFork schedule&rdquo;.</li>
   </ol>
   <details>
    <summary>Using a different app? ChatGPT, Cursor, VS Code, Gemini CLI, Codex, Claude Code, Muse</summary>
    <p class=muted>Every app below takes the same private link. Your link is filled in for you. Put it in your own user-level
    settings, not in a project folder you share or commit, because anyone who has it can use your logins.</p>

    <h3>Claude Code</h3>
    <pre class=snip>claude mcp add --transport http technion {{LINK}}</pre>

    <h3>ChatGPT</h3>
    <ol>
     <li>Open <b>Settings &rarr; Connectors</b> (called Apps in newer versions), then <b>Advanced</b>, and turn on <b>Developer mode</b>.</li>
     <li>Create a connector. Name it Technion and paste your link as the MCP server URL.</li>
     <li>For authentication choose <b>No authentication</b>: the link itself is the secret.</li>
     <li>Switch the connector on in the chat where you want to use it.</li>
    </ol>
    <p class=muted>Custom connectors depend on your ChatGPT plan, and on your workspace admin for Business and Enterprise. Menu names change.</p>

    <h3>Cursor</h3>
    <p class=muted>Add to <b>~/.cursor/mcp.json</b> (the global file, not a project's <b>.cursor/mcp.json</b>):</p>
    <pre class=snip>{
  "mcpServers": {
    "technion": { "url": "{{LINK}}" }
  }
}</pre>

    <h3>VS Code (GitHub Copilot)</h3>
    <p class=muted>Run <b>MCP: Add Server</b> from the Command Palette and choose HTTP, or add this to your user-level <b>mcp.json</b>:</p>
    <pre class=snip>{
  "servers": {
    "technion": { "type": "http", "url": "{{LINK}}" }
  }
}</pre>

    <h3>Gemini CLI</h3>
    <p class=muted>Add to <b>~/.gemini/settings.json</b>, restart, then type <b>/mcp</b> to check it connected:</p>
    <pre class=snip>{
  "mcpServers": {
    "technion": { "httpUrl": "{{LINK}}" }
  }
}</pre>

    <h3>Codex</h3>
    <pre class=snip>codex mcp add technion --url {{LINK}}</pre>

    <h3>Muse (Meta)</h3>
    <p>Muse builds the connection when you ask it to, and keeps your key in its secure store. Follow these steps in order:</p>
    <ol>
     <li>Start a <b>new</b> Muse chat and send this message. It has no secret in it:
      <pre class=snip>Create a custom connector for a remote MCP server (streamable HTTP, no OAuth).
Endpoint: {{ENDPOINT}}  (nothing after /mcp, no key in the URL)
The secret key must be sent as the HTTP header  Authorization: Bearer &lt;key&gt;.
Do NOT put the key in the URL. Show me the Connect card so I can enter the key
securely, then test it and list the tools.</pre></li>
     <li>Tap <b>Connect</b> on the card and paste <b>only the key</b> into the secure dialog:
      <pre class=snip>{{KEY}}</pre></li>
     <li>Muse tests it and lists the tools. In Muse&rsquo;s settings, keep approvals on for anything that changes your data,
      such as editing your CheeseFork schedule.</li>
    </ol>
    <p class=muted><b>Why not put the key in the address?</b> Muse&rsquo;s secure store swaps your real key in for HTTP
    headers, but it sent a placeholder when the key was part of the web address, and the server rejected it. Never paste your
    key into the Muse chat itself: that leaves it in the conversation history.</p>
    <p><b>Read this before connecting Moodle to Muse.</b> Muse&rsquo;s own dialog says information from a connector becomes part of
    your AI interactions, which Meta uses to improve its AI, and that Meta does not review custom connectors. Whatever the tools
    return, such as your course list, would be covered by that. If that is not acceptable to you, don&rsquo;t connect it there.
    If your link or key was ever pasted somewhere you don&rsquo;t trust, press &ldquo;Disconnect and delete my data&rdquo; below
    and connect again to get a new one.</p>

    <p class=muted>Not tested in every app. If a menu or file name differs, check that app&rsquo;s own MCP help for &ldquo;remote&rdquo; or &ldquo;streamable HTTP&rdquo; servers.</p>
   </details>
   <p class=row><button id=del class=ghost>Disconnect and delete my data</button></p>
  </div>
  <p class=muted id=s3-wait>Your link will appear here after step 2.</p>
 </div>
</section>
<footer>Unofficial. CheeseFork uses its own storage format, so it may break if that site changes. A Moodle login gives access to your whole Moodle account, so keep your link private.</footer>
</main>

<script>
const $ = (id) => document.getElementById(id);
const say = (t, cls) => { $("msg").textContent = t; $("msg").className = cls || ""; };
const hasExt = () => document.documentElement.dataset.cheeseforkExt === "1";
let url = null;
try { url = localStorage.getItem("connectorUrl"); } catch (e) {}
const welcome = new URLSearchParams(location.search).get("welcome");
let st = null;  // which services the server says are connected behind our link; null until known
const linked = () => !!url && (!st || st.connected);

function setStep(id, state) { $(id).className = "step " + state; }
function render() {
  const on = hasExt();
  $("ext-status").textContent = on ? "Extension detected." : "Extension not detected yet.";
  $("ext-status").className = on ? "ok" : "muted";
  $("ext-help").hidden = on;
  $("connect").disabled = !on;
  $("connect-moodle").disabled = !on;
  const mark = (id, ok) => { $(id).textContent = ok ? "\u2713 connected" : ""; $(id).className = ok ? "ok" : "muted"; };
  mark("cf-state", st && st.cheesefork); mark("moodle-state", st && st.moodle);
  $("welcome").hidden = !(welcome && on);
  $("n1").textContent = on ? "\u2713" : "1";
  setStep("s1", on ? "done" : "active");
  setStep("s2", !on ? "locked" : linked() ? "done" : "active");
  $("n2").textContent = linked() ? "\u2713" : "2";
  setStep("s3", linked() ? "active" : "locked");
  $("result").hidden = !linked(); $("s3-wait").hidden = linked();
  if (url) $("link").textContent = url;
  document.querySelectorAll(".snip").forEach((el) => {
    el.dataset.tpl = el.dataset.tpl || el.textContent;  // keep the {{LINK}} template; fill in the user's link
    // {{ENDPOINT}} is the address for apps with a separate key field; {{KEY}} is the secret part of the link
    let endpoint = "YOUR-ENDPOINT", key = "YOUR-KEY";
    try { const u = new URL(url); endpoint = u.origin + "/mcp"; key = u.pathname.split("/").filter(Boolean).pop(); } catch (e) {}
    el.textContent = el.dataset.tpl.split("{{LINK}}").join(url || "YOUR-LINK")
      .split("{{ENDPOINT}}").join(endpoint).split("{{KEY}}").join(key);
  });
}
function remember(u) {
  url = u;
  try { localStorage.setItem("connectorUrl", u); } catch (e) {}
}
function showLink(u) {
  remember(u);
  st = Object.assign({cheesefork: false, moodle: false}, st, {connected: true, cheesefork: true});
  say("CheeseFork connected.", "ok"); render();
}
function refreshStatus() {
  return fetch("/api/status", {method: "POST", body: JSON.stringify({connector: url})}).then((r) => r.json()).then((d) => {
    st = d;
    if (!d.connected && !waitingForMoodle) { url = null; try { localStorage.removeItem("connectorUrl"); } catch (e) {} }
    render(); return d;
  });
}
let waitingForMoodle = false;
async function waitForMoodle() {
  waitingForMoodle = true;
  for (let i = 0; i < 150; i++) {  // up to 5 minutes
    await new Promise((r) => setTimeout(r, 2000));
    const d = await refreshStatus().catch(() => null);
    if (d && d.moodle) { say("Moodle connected.", "ok"); break; }
  }
  waitingForMoodle = false;
}
render();
if (url) refreshStatus().catch(() => {});
document.addEventListener("cheesefork-ext-ready", render);
const poll = setInterval(render, 500); setTimeout(() => clearInterval(poll), 30000);

$("connect").onclick = () => { say("Connecting\u2026"); window.postMessage({type: "cf-connect"}, location.origin); };
$("connect-moodle").onclick = () => { say("Opening the Moodle login\u2026"); window.postMessage({type: "cf-connect-moodle"}, location.origin); };
window.addEventListener("message", (e) => {
  if (e.source !== window || !e.data || e.data.type !== "cf-connect-result") return;
  if (e.data.service === "moodle") {
    if (!e.data.ok) return say(e.data.message, "err");
    remember(e.data.connectorUrl);
    st = st || {connected: false, cheesefork: false, moodle: false};
    say("Log in to Moodle in the new tab. It closes by itself when you are connected.");
    render(); waitForMoodle();
  } else if (e.data.ok) { showLink(e.data.connectorUrl); if (e.data.reused) say("Reconnected. Your link is unchanged.", "ok"); }
  else say(e.data.message, "err");
});
$("copy").onclick = async () => { await navigator.clipboard.writeText(url); $("copy").textContent = "Copied!"; setTimeout(() => $("copy").textContent = "Copy link", 1500); };
$("del").onclick = async () => {
  if (!confirm("Delete your login from this server and disconnect Claude?")) return;
  const r = await fetch("/delete", {method: "POST", body: new URLSearchParams({connector: url})});
  window.postMessage({type: "cf-forget"}, location.origin);
  try { localStorage.removeItem("connectorUrl"); } catch (e) {}
  url = null; st = null; render();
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


def too_many(request: Request, bucket: str) -> Response | None:
    """429 if this client address used up the bucket. Limits are per address and generous, since a campus shares one."""
    ip = request.client.host if request.client else "unknown"
    if request.app.state.limits[bucket].allow(ip):
        return None
    return JSONResponse({"error": "too many requests, try again later"}, 429, {"Retry-After": "3600"})


SAFE_TO_SERVE_AS_IS = {"application/pdf"}


async def download_file(request: Request) -> Response:
    """Open a short-lived file link made by moodle_get_file_link: fetch the file from Moodle and pass it on."""
    if (limited := too_many(request, "download")) is not None:
        return limited
    link = request.app.state.file_links.take(request.path_params["token"])
    if link is None:
        return Response("This link expired or does not exist.", 404, headers={"Cache-Control": "no-store"})
    try:
        async with request.app.state.download_slots:  # a few at a time: each holds a whole file in memory
            data = await anyio.to_thread.run_sync(link.client.download, link.url)
    except TokenExpired:
        return Response("The Moodle login behind this link expired. Reconnect Moodle and ask again.", 502)
    except MoodleError as e:
        return Response(str(e), 502)
    kind = (link.mimetype or mimetypes.guess_type(link.filename)[0] or "").casefold()
    # Always a download, never rendered: a course file must not run as a page on this site's origin.
    return Response(data, media_type=kind if kind in SAFE_TO_SERVE_AS_IS else "application/octet-stream", headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(link.filename)}",
        "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox", "Cache-Control": "no-store",
        "Referrer-Policy": "no-referrer"})


async def healthz(request: Request) -> Response:
    request.app.state.store.db.execute("SELECT 1")  # fails (500) if the database is unusable
    return JSONResponse({"ok": True})


async def api_start(request: Request) -> Response:
    """Used by the browser extension: create a user and return its connector link + upload key."""
    if (limited := too_many(request, "start")) is not None:
        return limited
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
    """Does this connector link still exist, and which logins are behind it? (the link itself is the credential)"""
    try:
        connector = str(json.loads(await request.body())["connector"]).rstrip("/").rsplit("/", 1)[-1]
    except (ValueError, KeyError):
        return JSONResponse({"error": "bad request"}, 400)
    return JSONResponse(request.app.state.store.status(connector))


async def _connector_body(request: Request, *fields: str) -> dict | None:
    try:
        data = json.loads(await request.body())
        body = {f: str(data[f]) for f in fields}
        body["connector"] = str(data["connector"]).rstrip("/").rsplit("/", 1)[-1]
        return body
    except (ValueError, KeyError, TypeError):
        return None


async def api_moodle_start(request: Request) -> Response:
    """Extension step 1: issue a passport and return the Moodle SSO launch URL to open."""
    if (limited := too_many(request, "moodle")) is not None:
        return limited
    body = await _connector_body(request)
    if body is None:
        return JSONResponse({"error": "bad request"}, 400)
    passport = request.app.state.store.new_moodle_passport(body["connector"])
    if passport is None:
        return JSONResponse({"error": "unknown link"}, 403)
    return JSONResponse({"launch_url": moodle_auth.launch_url(moodle_site(), passport)})


async def api_moodle_token(request: Request) -> Response:
    """Extension step 2: the extension caught the moodlemobile:// redirect; verify and store it."""
    if (limited := too_many(request, "moodle")) is not None:
        return limited
    body = await _connector_body(request, "callback")
    if body is None:
        return JSONResponse({"error": "bad request"}, 400)
    store: Store = request.app.state.store
    passport = store.moodle_passport(body["connector"])
    if not passport:
        return JSONResponse({"error": "no Moodle login in progress"}, 403)
    try:
        creds = moodle_auth.decode_callback(body["callback"], moodle_site(), passport)
    except ValueError as e:
        return JSONResponse({"error": str(e)}, 400)
    store.save_moodle(body["connector"], creds)
    return JSONResponse({"ok": True})


async def delete(request: Request) -> Response:
    form = await request.form()
    connector = str(form.get("connector", "")).rstrip("/").rsplit("/", 1)[-1]
    ok = request.app.state.store.delete(connector)
    return JSONResponse({"deleted": ok}, 200 if ok else 404)


def key_from_headers(scope) -> str | None:
    """The user's key when sent as a header instead of in the URL, for apps with a 'website + key' form.

    Accepts `Authorization: Bearer <key>`, a bare `Authorization: <key>`, or `X-API-Key: <key>`.
    """
    headers = {k.decode("latin-1").lower(): v.decode("latin-1").strip() for k, v in scope["headers"]}
    value = headers.get("authorization") or headers.get("x-api-key") or ""
    if value.lower().startswith("bearer "):
        value = value[7:].strip()
    return value or None


class Router:
    """Routes /mcp/<secret> (key in the URL) or /mcp with a key header to the MCP app, with that user's logins in context."""

    def __init__(self, web: Starlette, mcp_app):
        self.web = web
        self.mcp_app = mcp_app

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")  # lifespan events have no path
        if scope["type"] == "lifespan" or not (path == "/mcp" or path.startswith("/mcp/")):
            return await self.web(scope, receive, send)
        # Ignore empty segments, so "/mcp//key" and "/mcp/key/" (clients that join "/mcp/" and "/key" or add a slash)
        # reach the same place as "/mcp/key". The key itself is still matched exactly, apart from stray whitespace.
        parts = [p for p in path.split("/") if p]
        via_header = len(parts) == 1
        secret = key_from_headers(scope) if via_header else parts[1].strip()
        store: Store = self.web.state.store
        creds = store.credentials_for(secret) if secret else None
        moodle = store.moodle_for(secret, moodle_site()) if secret else None
        if not creds and not moodle:
            # Log only the SHAPE of the rejected key (letters, digits, "-" and "_" masked), never its characters, so a
            # client that mangles the key (extra slash, space, newline, wrong length) can be diagnosed.
            raw = scope["path"] if not via_header else (dict(scope["headers"]).get(b"authorization", b"").decode("latin-1"))
            log.warning("unknown key via %s, shape %r", "header" if via_header else "path", re.sub(r"[A-Za-z0-9_-]", "x", raw))
            if via_header:  # tell the client its key is missing or wrong, so it shows an auth error
                return await Response("Missing or unknown key", 401, headers={"WWW-Authenticate": "Bearer"})(scope, receive, send)
            return await Response("Unknown or not connected", 404)(scope, receive, send)
        if creds:
            tokens = TokenSource(creds, on_refresh=lambda c: store.update_refresh(secret, c))
            doc = SemesterDoc(tokens, creds.uid)
        else:
            doc = CheeseForkNotConnected()
        doc_reset = service.current_doc.set(doc)
        moodle_reset = current_client.set(MoodleClient(moodle) if moodle else NotConnected())
        try:
            await self.mcp_app(dict(scope, path="/mcp"), receive, send)
        finally:
            current_client.reset(moodle_reset)
            service.current_doc.reset(doc_reset)


def create_app(store: Store | None = None) -> Router:
    public_url = os.environ.get("TECHNION_MCP_PUBLIC_URL")
    # Links need the server's own public address. Without it (a bare local run) the link tool is not offered.
    file_links = FileLinks(public_url) if public_url else None
    mcp = build_mcp(file_links)
    mcp_app = mcp.streamable_http_app()

    @contextlib.asynccontextmanager
    async def lifespan(app):
        async with mcp.session_manager.run():
            yield

    web = Starlette(
        routes=[
            Route("/", home),
            Route("/healthz", healthz),
            Route("/extension.zip", extension_zip),
            Route("/dl/{token}/{name:path}", download_file),
            Route("/api/start", api_start, methods=["POST"]),
            Route("/api/token", api_token, methods=["POST", "OPTIONS"]),
            Route("/api/status", api_status, methods=["POST"]),
            Route("/api/moodle/start", api_moodle_start, methods=["POST"]),
            Route("/api/moodle/token", api_moodle_token, methods=["POST"]),
            Route("/delete", delete, methods=["POST"]),
        ],
        lifespan=lifespan,
    )
    web.state.store = store or make_store()
    web.state.limits = {"start": RateLimiter(60, 3600), "moodle": RateLimiter(120, 3600),
                        "download": RateLimiter(120, 3600)}
    web.state.file_links = file_links or FileLinks("http://localhost")  # route stays valid; it just has no links
    web.state.download_slots = anyio.Semaphore(4)
    return Router(web, mcp_app)


def main() -> None:
    import uvicorn

    # access_log is off on purpose: the request path /mcp/<secret> is the user's private link.
    uvicorn.run(create_app(), host=os.environ.get("HOST", "0.0.0.0"), port=int(os.environ.get("PORT", "8000")),
                access_log=False)
