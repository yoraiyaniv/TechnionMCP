"""Public CheeseFork course data (semester list and per-semester course files)."""
import json
import re
import time
from pathlib import Path

import httpx

CACHE_DIR = Path.home() / ".cache" / "technion-mcp"
CACHE_TTL = 6 * 3600
DAYS = ["ראשון", "שני", "שלישי", "רביעי", "חמישי", "שישי", "שבת"]


def _fetch_cached(url: str, name: str) -> str:
    path = CACHE_DIR / name
    if path.exists() and time.time() - path.stat().st_mtime < CACHE_TTL:
        return path.read_text(encoding="utf-8")
    resp = httpx.get(url, timeout=60, follow_redirects=True)
    resp.raise_for_status()
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(resp.text, encoding="utf-8")
    return resp.text


def semesters() -> dict:
    """Return {"202601": {"start": ..., "end": ...}} for visible semesters."""
    html = _fetch_cached("https://cheesefork.cf/", "index.html")
    block = re.search(r"availableSemesters\s*=\s*(\{.*?\n\s*\})\s*;", html, re.S)
    if not block:
        raise RuntimeError("Could not find the semester list on cheesefork.cf")
    data = json.loads(block.group(1))
    return {k: v for k, v in data.items() if not k.endswith("_")}


def course_file_url(semester: str) -> str:
    if semester < "202401":
        return f"https://ug.cheesefork.cf/courses_{semester}.min.js"
    n = int(semester[4:]) - 1 + 200
    return f"https://sap.cheesefork.cf/courses_{semester[:4]}_{n}.min.js"


def parse_course_file(text: str) -> list:
    body = text.split("=", 1)[1].strip().rstrip(";")
    return json.loads(body)


def load_courses(semester: str) -> dict:
    """Return {course_number: {"general": ..., "schedule": [...]}}."""
    if semester not in semesters():
        raise ValueError(f"Unknown semester {semester}. Use cheesefork_list_semesters.")
    text = _fetch_cached(course_file_url(semester), f"courses_{semester}.js")
    return {c["general"]["מספר מקצוע"]: c for c in parse_course_file(text)}


def search(semester: str, query: str = "", faculty: str = "", limit: int = 20) -> list:
    q = query.strip().lower()
    out = []
    for num, c in load_courses(semester).items():
        g = c["general"]
        if faculty and faculty not in g.get("פקולטה", ""):
            continue
        if q and q not in num and q not in g["שם מקצוע"].lower():
            continue
        out.append({"course": num, "name": g["שם מקצוע"], "faculty": g.get("פקולטה"), "points": g.get("נקודות")})
        if len(out) >= limit:
            break
    return out


def get_course(semester: str, course: str) -> dict:
    try:
        return load_courses(semester)[course]
    except KeyError:
        raise ValueError(f"Course {course} not found in semester {semester}") from None


def hex_lesson_type(name: str, course: str) -> str:
    """CheeseFork's Firestore key for a lesson type (UTF-16 units as 4 hex digits)."""
    if re.match(r"^(394[89]\d\d|03940[89]\d\d)$", course):
        return "sport"
    data = name.encode("utf-16-be")
    return "".join(f"{int.from_bytes(data[i:i + 2], 'big'):04x}" for i in range(0, len(data), 2))


def decode_lesson_type(key: str) -> str:
    if key == "sport":
        return key
    return bytes.fromhex(key).decode("utf-16-be")


def parse_slot(lesson: dict) -> tuple[int, int, int] | None:
    """(day_index, start_minute, end_minute) for a schedule entry, or None."""
    m = re.match(r"(\d+):(\d+)\s*-\s*(\d+):(\d+)", lesson.get("שעה", ""))
    if lesson.get("יום") not in DAYS or not m:
        return None
    h1, m1, h2, m2 = map(int, m.groups())
    return DAYS.index(lesson["יום"]), h1 * 60 + m1, h2 * 60 + m2


def find_conflicts(slots: list[dict]) -> list:
    """slots: [{"course","type","group","day","start","end"}]; returns overlapping pairs."""
    out = []
    for i, a in enumerate(slots):
        for b in slots[i + 1:]:
            if a["day"] == b["day"] and a["start"] < b["end"] and b["start"] < a["end"]:
                out.append([f"{a['course']} {a['type']} {a['group']}", f"{b['course']} {b['type']} {b['group']}"])
    return out
