"""SQLite user store; refresh tokens are encrypted at rest with a Fernet key."""
import hashlib
import json
import secrets
import sqlite3

from cryptography.fernet import Fernet

from ..auth import Credentials as MoodleCredentials
from ..cheesefork.auth import Credentials


def _h(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class Store:
    def __init__(self, path: str, secret_key: str):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS users (connector_hash TEXT PRIMARY KEY, upload_hash TEXT UNIQUE,"
            " uid TEXT, token BLOB)"
        )
        for column in ("moodle_passport TEXT", "moodle_token BLOB"):  # added after first release
            try:
                self.db.execute(f"ALTER TABLE users ADD COLUMN {column}")
            except sqlite3.OperationalError:
                pass  # column already exists
        self.fernet = Fernet(secret_key.encode())

    def create_user(self) -> tuple[str, str]:
        """Return (connector_secret, upload_key); only their hashes are stored."""
        connector, upload = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        with self.db:
            self.db.execute("INSERT INTO users (connector_hash, upload_hash) VALUES (?, ?)", (_h(connector), _h(upload)))
        return connector, upload

    def save_token(self, upload_key: str, creds: Credentials) -> bool:
        with self.db:
            cur = self.db.execute(
                "UPDATE users SET uid = ?, token = ? WHERE upload_hash = ?",
                (creds.uid, self.fernet.encrypt(creds.refresh_token.encode()), _h(upload_key)),
            )
        return cur.rowcount == 1

    def save_token_for_connector(self, connector: str, creds: Credentials) -> bool:
        """Refresh the stored login for an existing connector link."""
        with self.db:
            cur = self.db.execute(
                "UPDATE users SET uid = ?, token = ? WHERE connector_hash = ?",
                (creds.uid, self.fernet.encrypt(creds.refresh_token.encode()), _h(connector)),
            )
        return cur.rowcount == 1

    def credentials_for(self, connector: str) -> Credentials | None:
        row = self.db.execute("SELECT uid, token FROM users WHERE connector_hash = ?", (_h(connector),)).fetchone()
        if not row or not row[1]:
            return None
        return Credentials(row[0], self.fernet.decrypt(row[1]).decode())

    def update_refresh(self, connector: str, creds: Credentials) -> None:
        with self.db:
            self.db.execute(
                "UPDATE users SET token = ? WHERE connector_hash = ?",
                (self.fernet.encrypt(creds.refresh_token.encode()), _h(connector)),
            )

    def new_moodle_passport(self, connector: str) -> str | None:
        """Issue a single-use passport for a Moodle login attempt; None if the link is unknown."""
        passport = secrets.token_hex(16)
        with self.db:
            cur = self.db.execute("UPDATE users SET moodle_passport = ? WHERE connector_hash = ?", (passport, _h(connector)))
        return passport if cur.rowcount == 1 else None

    def moodle_passport(self, connector: str) -> str | None:
        row = self.db.execute("SELECT moodle_passport FROM users WHERE connector_hash = ?", (_h(connector),)).fetchone()
        return row[0] if row else None

    def save_moodle(self, connector: str, creds: MoodleCredentials) -> bool:
        """Store the Moodle token encrypted and burn the passport so a callback can't be replayed."""
        blob = self.fernet.encrypt(json.dumps({"token": creds.token, "privatetoken": creds.privatetoken}).encode())
        with self.db:
            cur = self.db.execute(
                "UPDATE users SET moodle_token = ?, moodle_passport = NULL WHERE connector_hash = ?", (blob, _h(connector))
            )
        return cur.rowcount == 1

    def moodle_for(self, connector: str, site: str) -> MoodleCredentials | None:
        row = self.db.execute("SELECT moodle_token FROM users WHERE connector_hash = ?", (_h(connector),)).fetchone()
        if not row or not row[0]:
            return None
        data = json.loads(self.fernet.decrypt(row[0]))
        return MoodleCredentials(site, data["token"], data["privatetoken"])

    def status(self, connector: str) -> dict:
        """Which services are connected behind this link."""
        row = self.db.execute(
            "SELECT token IS NOT NULL, moodle_token IS NOT NULL FROM users WHERE connector_hash = ?", (_h(connector),)
        ).fetchone()
        cheesefork, moodle = (bool(row[0]), bool(row[1])) if row else (False, False)
        return {"connected": cheesefork or moodle, "cheesefork": cheesefork, "moodle": moodle}

    def delete(self, connector: str) -> bool:
        with self.db:
            return self.db.execute("DELETE FROM users WHERE connector_hash = ?", (_h(connector),)).rowcount == 1
