"""Short-lived download links, so an agent that can fetch a URL can get a course file byte-for-byte.

A link is a random secret in memory only: it expires, allows a few downloads, and is gone after a restart. It never
contains the user's Moodle token; the server fetches the file from Moodle when the link is opened.
"""
import secrets
import time
from dataclasses import dataclass
from urllib.parse import quote

TTL_SECONDS, MAX_DOWNLOADS, MAX_LINKS = 600, 3, 2000


@dataclass
class Link:
    client: object  # the user's MoodleClient
    url: str  # Moodle's own file URL (never shown to anyone)
    filename: str
    mimetype: str | None
    expires: float
    uses_left: int


class FileLinks:
    def __init__(self, public_url: str, clock=time.monotonic):
        self.public_url = public_url.rstrip("/")
        self.clock = clock
        self.links: dict[str, Link] = {}

    def create(self, client, url: str, filename: str, mimetype: str | None) -> dict:
        now = self.clock()
        for token in [t for t, link in self.links.items() if link.expires <= now]:
            del self.links[token]
        if len(self.links) >= MAX_LINKS:
            raise RuntimeError("Too many download links are open right now. Try again in a few minutes.")
        token = secrets.token_urlsafe(32)
        self.links[token] = Link(client, url, filename, mimetype, now + TTL_SECONDS, MAX_DOWNLOADS)
        return {"url": f"{self.public_url}/dl/{token}/{quote(filename)}", "expires_in_seconds": TTL_SECONDS,
                "max_downloads": MAX_DOWNLOADS}

    def take(self, token: str) -> Link | None:
        """The link if it is valid, using up one download."""
        link = self.links.get(token)
        if link is None or link.expires <= self.clock() or link.uses_left <= 0:
            self.links.pop(token, None)
            return None
        link.uses_left -= 1
        return link
