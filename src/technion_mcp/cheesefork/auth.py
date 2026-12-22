"""One-time Firebase login for CheeseFork; the refresh token is stored on disk."""
import json
import os
import secrets
import threading
import time
from dataclasses import asdict, dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import httpx

CREDENTIALS_PATH = Path.home() / ".config" / "technion-mcp" / "cheesefork.json"
# Public web config shipped in cheesefork.js.
API_KEY = "AIzaSyAfKPyTM83mkLgdQTdx9YS9UXywiswwIYI"
AUTH_DOMAIN = "cheesefork-de9af.firebaseapp.com"
_HEADERS = {"Referer": "https://cheesefork.cf/", "Origin": "https://cheesefork.cf"}


class LoginRequired(Exception):
    """No usable CheeseFork login; the user must run `technion-mcp cheesefork-login`."""


@dataclass
class Credentials:
    uid: str
    refresh_token: str


def save_credentials(creds: Credentials) -> None:
    CREDENTIALS_PATH.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(CREDENTIALS_PATH, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(asdict(creds), f)


def load_credentials() -> Credentials:
    try:
        return Credentials(**json.loads(CREDENTIALS_PATH.read_text()))
    except FileNotFoundError:
        raise LoginRequired("Not logged in to CheeseFork. Run `technion-mcp cheesefork-login`.") from None


def login_with_password(email: str, password: str) -> Credentials:
    resp = httpx.post(
        f"https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key={API_KEY}",
        json={"email": email, "password": password, "returnSecureToken": True},
        headers=_HEADERS,
        timeout=30,
    )
    resp.raise_for_status()
    body = resp.json()
    return Credentials(body["localId"], body["refreshToken"])


_PAGE = """<!doctype html><meta charset=utf-8><title>CheeseFork login</title>
<p id=s>Opening Google sign-in…</p><button id=b>Sign in with Google</button>
<script src="https://www.gstatic.com/firebasejs/12.4.0/firebase-app-compat.js"></script>
<script src="https://www.gstatic.com/firebasejs/12.4.0/firebase-auth-compat.js"></script>
<script>
firebase.initializeApp({apiKey: "%(key)s", authDomain: "%(domain)s"});
document.getElementById("b").onclick = async () => {
  try {
    const r = await firebase.auth().signInWithPopup(new firebase.auth.GoogleAuthProvider());
    await fetch("/done/%(nonce)s", {method: "POST", body: JSON.stringify(
      {uid: r.user.uid, refreshToken: r.user.refreshToken})});
    document.getElementById("s").textContent = "Done. You can close this tab.";
  } catch (e) { document.getElementById("s").textContent = "Failed: " + e.message; }
};
</script>"""


def login_with_browser() -> Credentials:
    """Serve a local Firebase sign-in page and wait for the refresh token."""
    nonce = secrets.token_urlsafe(16)
    result: dict = {}
    done = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            page = _PAGE % {"key": API_KEY, "domain": AUTH_DOMAIN, "nonce": nonce}
            self.send_response(200 if self.path == f"/{nonce}" else 404)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            if self.path == f"/{nonce}":
                self.wfile.write(page.encode())

        def do_POST(self):
            if self.path != f"/done/{nonce}":
                self.send_response(404)
                self.end_headers()
                return
            result.update(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(204)
            self.end_headers()
            done.set()

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    import webbrowser

    url = f"http://localhost:{server.server_port}/{nonce}"
    print(f"Opening {url}")
    webbrowser.open(url)
    try:
        if not done.wait(300):
            raise LoginRequired("Timed out waiting for sign-in")
    finally:
        server.shutdown()
    return Credentials(result["uid"], result["refreshToken"])


class TokenSource:
    """Exchanges the stored refresh token for short-lived ID tokens."""

    def __init__(self, creds: Credentials, on_refresh=None):
        self.creds = creds
        self.on_refresh = on_refresh or save_credentials
        self._id_token: str | None = None
        self._expires = 0.0

    def id_token(self) -> str:
        if self._id_token and time.time() < self._expires - 60:
            return self._id_token
        resp = httpx.post(
            f"https://securetoken.googleapis.com/v1/token?key={API_KEY}",
            data={"grant_type": "refresh_token", "refresh_token": self.creds.refresh_token},
            headers=_HEADERS,
            timeout=30,
        )
        if resp.status_code != 200:
            raise LoginRequired("CheeseFork session expired. Run `technion-mcp cheesefork-login` again.")
        body = resp.json()
        self._id_token = body["id_token"]
        self._expires = time.time() + int(body["expires_in"])
        if body.get("refresh_token") and body["refresh_token"] != self.creds.refresh_token:
            self.creds.refresh_token = body["refresh_token"]
            self.on_refresh(self.creds)
        return self._id_token
