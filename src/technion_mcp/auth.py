"""Moodle mobile SSO token login and credential storage."""
import base64
import hashlib
import json
import os
import secrets
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import quote

CREDENTIALS_PATH = Path.home() / ".config" / "technion-mcp" / "credentials.json"


@dataclass
class Credentials:
    site: str
    token: str
    privatetoken: str | None = None


def new_passport() -> str:
    return secrets.token_hex(16)


def launch_url(site: str, passport: str) -> str:
    return (
        f"{site}/admin/tool/mobile/launch.php"
        f"?service=moodle_mobile_app&passport={quote(passport)}&urlscheme=moodlemobile"
    )


def decode_callback(callback: str, site: str, passport: str) -> Credentials:
    """Decode `moodlemobile://token=<base64>` into credentials.

    The base64 payload is `siteid:::token[:::privatetoken]`, where siteid is
    md5(site + passport). Checking it guards against a spoofed callback.
    """
    if not callback.strip().startswith("moodlemobile://token="):
        raise ValueError(
            "That is not the callback link. It must start with `moodlemobile://token=` "
            "and appears only after you finish the SSO login."
        )
    payload = callback.strip().split("token=", 1)[1]
    payload += "=" * (-len(payload) % 4)
    try:
        parts = base64.b64decode(payload).decode().split(":::")
    except ValueError:
        raise ValueError("The callback link's token could not be decoded; copy the whole link.") from None
    if len(parts) < 2:
        raise ValueError("Callback did not contain a token")
    if parts[0] != hashlib.md5((site + passport).encode()).hexdigest():
        raise ValueError("Callback site id does not match this login attempt")
    return Credentials(site, parts[1], parts[2] if len(parts) > 2 else None)


def save_credentials(creds: Credentials) -> None:
    CREDENTIALS_PATH.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(CREDENTIALS_PATH, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(asdict(creds), f)


def load_credentials() -> Credentials:
    try:
        return Credentials(**json.loads(CREDENTIALS_PATH.read_text()))
    except FileNotFoundError:
        raise RuntimeError("Not logged in. Run `technion-mcp login` first.") from None
