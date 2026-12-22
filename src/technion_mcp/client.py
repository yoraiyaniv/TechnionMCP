"""Thin Moodle web service REST client."""
import httpx

from .auth import Credentials


class TokenExpired(Exception):
    """The stored token was rejected; the user must log in again."""


class MoodleError(Exception):
    pass


def public_config(site: str) -> dict:
    return call(site, None, "tool_mobile_get_public_config")


def call(site: str, token: str | None, function: str, **params):
    data = {"wsfunction": function, "moodlewsrestformat": "json", **params}
    if token:
        data["wstoken"] = token
    resp = httpx.post(f"{site}/webservice/rest/server.php", data=data, timeout=30)
    resp.raise_for_status()
    body = resp.json()
    if isinstance(body, dict) and "exception" in body:
        if body.get("errorcode") == "invalidtoken":
            raise TokenExpired("Moodle token expired or revoked. Run `technion-mcp login` again.")
        raise MoodleError(f"{body.get('errorcode')}: {body.get('message')}")
    return body


class MoodleClient:
    def __init__(self, creds: Credentials):
        self.creds = creds

    def call(self, function: str, **params):
        return call(self.creds.site, self.creds.token, function, **params)
