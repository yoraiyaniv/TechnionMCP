"""Thin Moodle web service REST client."""
import json
import logging
from urllib.parse import urlparse

import httpx

from .auth import Credentials


# httpx logs every request URL at INFO. Logs must never hold a user's file names or anything token-like.
logging.getLogger("httpx").setLevel(logging.WARNING)

# Technion's Moodle intermittently drops new connections, so fail fast on connect and retry.
_http = httpx.Client(
    transport=httpx.HTTPTransport(retries=3),
    timeout=httpx.Timeout(30, connect=8),
)


class TokenExpired(Exception):
    """The stored token was rejected; the user must log in again."""


class MoodleError(Exception):
    pass


def public_config(site: str) -> dict:
    # Needs no token, but is served by the no-login AJAX endpoint, not the REST server.
    resp = _http.post(
        f"{site}/lib/ajax/service-nologin.php",
        params={"info": "tool_mobile_get_public_config"},
        json=[{"index": 0, "methodname": "tool_mobile_get_public_config", "args": {}}]
    )
    resp.raise_for_status()
    result = resp.json()[0]
    if result.get("error"):
        raise MoodleError(str(result.get("exception") or result))
    return result["data"]


def call(site: str, token: str | None, function: str, **params):
    data = {"wsfunction": function, "moodlewsrestformat": "json", **params}
    if token:
        data["wstoken"] = token
    resp = _http.post(f"{site}/webservice/rest/server.php", data=data)
    resp.raise_for_status()
    body = resp.json()
    if isinstance(body, dict) and "exception" in body:
        if body.get("errorcode") == "invalidtoken":
            raise TokenExpired(
                "Moodle login expired or was revoked. Reconnect Moodle in the extension or on the setup page "
                "(or run `technion-mcp login` if you use the local server)."
            )
        raise MoodleError(f"{body.get('errorcode')}: {body.get('message')}")
    return body


MAX_DOWNLOAD_BYTES = 30_000_000  # the largest file in a real course was 24 MB; this also bounds server memory


def download(site: str, token: str, url: str, max_bytes: int = MAX_DOWNLOAD_BYTES) -> bytes:
    """Fetch a course file. The URL comes from Moodle's own file listing and the token goes in the query, so only
    this site's pluginfile endpoint is allowed, redirects are refused, and errors never repeat the URL. The token is
    sent in the POST body, not the query string, so it cannot end up in any log that records URLs."""
    parsed, home = urlparse(url), urlparse(site)
    if (parsed.scheme, parsed.netloc) != (home.scheme, home.netloc) or "/pluginfile.php/" not in parsed.path:
        raise MoodleError("Refusing to download from an address that is not a file on this Moodle site.")
    chunks, size = [], 0
    try:
        with _http.stream("POST", url, data={"token": token}, follow_redirects=False) as resp:
            if resp.status_code != 200:
                raise MoodleError(f"Moodle answered the file download with HTTP {resp.status_code}.")
            if int(resp.headers.get("content-length") or 0) > max_bytes:
                raise MoodleError(f"The file is larger than the {max_bytes // 1_000_000} MB limit.")
            for chunk in resp.iter_bytes():
                size += len(chunk)
                if size > max_bytes:
                    raise MoodleError(f"The file is larger than the {max_bytes // 1_000_000} MB limit.")
                chunks.append(chunk)
    except httpx.HTTPError as e:  # its message can contain the URL, which has the token in it
        raise MoodleError(f"The file download failed ({type(e).__name__}). Try again.") from None
    data = b"".join(chunks)
    # Moodle reports download problems as a normal 200 response with a JSON or HTML body.
    if data[:1] == b"{":
        try:
            body = json.loads(data)
        except ValueError:
            body = None
        if isinstance(body, dict) and "errorcode" in body and "error" in body:
            if body["errorcode"] == "invalidtoken":
                raise TokenExpired(
                    "Moodle login expired or was revoked. Reconnect Moodle in the extension or on the setup page "
                    "(or run `technion-mcp login` if you use the local server)."
                )
            raise MoodleError(f"Moodle refused the file: {body['errorcode']}")
    if b"<title>Request Rejected</title>" in data[:600]:
        raise MoodleError("Technion's firewall rejected this download (it blocks some file types, such as .exe).")
    return data


class MoodleClient:
    def __init__(self, creds: Credentials):
        self.creds = creds

    def call(self, function: str, **params):
        return call(self.creds.site, self.creds.token, function, **params)

    def download(self, url: str) -> bytes:
        return download(self.creds.site, self.creds.token, url)
