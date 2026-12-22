"""Thin Moodle web service REST client."""
import httpx

from .auth import Credentials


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


class MoodleClient:
    def __init__(self, creds: Credentials):
        self.creds = creds

    def call(self, function: str, **params):
        return call(self.creds.site, self.creds.token, function, **params)
