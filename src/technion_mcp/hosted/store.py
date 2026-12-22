"""SQLite user store; refresh tokens are encrypted at rest with a Fernet key."""
import hashlib
import secrets
import sqlite3

from cryptography.fernet import Fernet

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

    def delete(self, connector: str) -> bool:
        with self.db:
            return self.db.execute("DELETE FROM users WHERE connector_hash = ?", (_h(connector),)).rowcount == 1
