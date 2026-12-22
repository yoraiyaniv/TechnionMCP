import base64
import hashlib

import httpx
import pytest

from technion_mcp import auth, client


def make_callback(site, passport, token="tok", private="priv", siteid=None):
    siteid = siteid or hashlib.md5((site + passport).encode()).hexdigest()
    raw = ":::".join([siteid, token, private])
    return "moodlemobile://token=" + base64.b64encode(raw.encode()).decode()


def test_decode_callback_ok():
    creds = auth.decode_callback(make_callback("https://m.x", "p"), "https://m.x", "p")
    assert (creds.token, creds.privatetoken) == ("tok", "priv")


def test_decode_callback_rejects_wrong_site_id():
    with pytest.raises(ValueError):
        auth.decode_callback(make_callback("https://m.x", "p", siteid="bad"), "https://m.x", "p")


def test_invalid_token_raises_token_expired(monkeypatch):
    body = {"exception": "moodle_exception", "errorcode": "invalidtoken", "message": "x"}
    monkeypatch.setattr(
        client._http, "post", lambda *a, **k: httpx.Response(200, json=body, request=httpx.Request("POST", "http://x"))
    )
    with pytest.raises(client.TokenExpired):
        client.call("https://m.x", "t", "core_webservice_get_site_info")


def test_save_and_load_credentials(tmp_path, monkeypatch):
    monkeypatch.setattr(auth, "CREDENTIALS_PATH", tmp_path / "c" / "credentials.json")
    auth.save_credentials(auth.Credentials("https://m.x", "t", "p"))
    assert auth.load_credentials().token == "t"
    assert oct(auth.CREDENTIALS_PATH.stat().st_mode & 0o777) == "0o600"
