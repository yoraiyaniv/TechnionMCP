"""Minimal Firestore REST client for a user's CheeseFork semester document."""
import httpx

from .auth import TokenSource

BASE = "https://firestore.googleapis.com/v1/projects/cheesefork-de9af/databases/(default)/documents"


def encode(v):
    if v is None:
        return {"nullValue": None}
    if isinstance(v, bool):
        return {"booleanValue": v}
    if isinstance(v, int):
        return {"integerValue": str(v)}
    if isinstance(v, float):
        return {"doubleValue": v}
    if isinstance(v, str):
        return {"stringValue": v}
    if isinstance(v, list):
        return {"arrayValue": {"values": [encode(x) for x in v]}}
    if isinstance(v, dict):
        return {"mapValue": {"fields": {k: encode(x) for k, x in v.items()}}}
    raise TypeError(f"Cannot encode {type(v)}")


def decode(v):
    (kind, val), = v.items()
    if kind == "nullValue":
        return None
    if kind == "integerValue":
        return int(val)
    if kind == "arrayValue":
        return [decode(x) for x in val.get("values", [])]
    if kind == "mapValue":
        return {k: decode(x) for k, x in val.get("fields", {}).items()}
    return val


def field_path(*parts: str) -> str:
    return ".".join("`" + p.replace("\\", "\\\\").replace("`", "\\`") + "`" for p in parts)


class SemesterDoc:
    def __init__(self, tokens: TokenSource, uid: str):
        self.tokens, self.uid = tokens, uid

    def _url(self, semester: str) -> str:
        return f"{BASE}/users/{self.uid}/semesters/{semester}"

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.tokens.id_token()}"}

    def get(self, semester: str) -> dict:
        resp = httpx.get(self._url(semester), headers=self._headers(), timeout=30)
        if resp.status_code == 404:
            return {}
        resp.raise_for_status()
        return {k: decode(v) for k, v in resp.json().get("fields", {}).items()}

    def update(self, semester: str, sets: dict[tuple, object], deletes: list[tuple] = ()) -> None:
        """Set/delete fields by path tuple, e.g. ("202601_0234", "0005...") — like Firestore update()."""
        # Nested sets are expressed in the body as nested maps matching each path.
        fields: dict = {}
        for path, value in sets.items():
            node = fields
            for p in path[:-1]:
                node = node.setdefault(p, {"mapValue": {"fields": {}}})["mapValue"]["fields"]
            node[path[-1]] = encode(value)
        mask = [field_path(*p) for p in [*sets, *deletes]]
        params = [("updateMask.fieldPaths", m) for m in mask]
        resp = httpx.patch(
            self._url(semester), params=params, json={"fields": fields}, headers=self._headers(), timeout=30
        )
        resp.raise_for_status()
