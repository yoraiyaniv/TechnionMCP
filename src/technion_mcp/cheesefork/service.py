"""CheeseFork calendar operations built on courses + Firestore."""
import time
from contextvars import ContextVar

from . import courses
from .auth import TokenSource, load_credentials
from .firestore import SemesterDoc

_doc: SemesterDoc | None = None
# Set per request by the hosted server; falls back to the local credentials file.
current_doc: ContextVar[SemesterDoc | None] = ContextVar("current_doc", default=None)


def doc() -> SemesterDoc:
    global _doc
    if current_doc.get() is not None:
        return current_doc.get()
    if _doc is None:
        creds = load_credentials()
        _doc = SemesterDoc(TokenSource(creds), creds.uid)
    return _doc


def _recent(semester: str) -> bool:
    # The web client stores a catalog snapshot only for the last four semesters.
    return semester in sorted(courses.semesters())[-4:]


def get_schedule(semester: str) -> dict:
    data = doc().get(semester)
    catalog = courses.load_courses(semester)
    result, slots = [], []
    for num in data.get(f"{semester}_courses", []):
        chosen = data.get(f"{semester}_{num}", {})
        course = catalog.get(num)
        entry = {"course": num, "name": course["general"]["שם מקצוע"] if course else None, "selected": []}
        for key, event_id in chosen.items():
            ltype = courses.decode_lesson_type(key)
            if event_id == "-":
                entry["selected"].append({"type": ltype, "hidden": True})
                continue
            # A lesson id can be shared by several groups (e.g. one lecture for groups 31-34).
            meetings = [s for s in (course or {}).get("schedule", [])
                        if s.get("מס.") == event_id and courses.hex_lesson_type(s["סוג"], num) == key]
            if meetings:
                groups = sorted({s["קבוצה"] for s in meetings})
                unique = list({(s["יום"], s["שעה"], s.get("בניין"), s.get("חדר")): s for s in meetings}.values())
                entry["selected"].append({"type": ltype, "groups": groups, "meetings": unique})
                for s in unique:
                    slot = courses.parse_slot(s)
                    if slot:
                        slots.append({"course": num, "type": ltype, "group": groups[0],
                                      "day": slot[0], "start": slot[1], "end": slot[2]})
        if course:
            g = course["general"]
            entry["exams"] = {k: g[k] for k in ("מועד א", "מועד ב") if k in g}
        result.append(entry)
    return {
        "semester": semester,
        "courses": result,
        "custom_events": data.get(f"{semester}_custom_events", {}),
        "conflicts": courses.find_conflicts(slots),
        "share_link": f"https://cheesefork.cf/?semester={semester}&uid={doc().uid}",
    }


def add_course(semester: str, course: str) -> dict:
    cdata = courses.get_course(semester, course)
    d = doc().get(semester)
    current = d.get(f"{semester}_courses", [])
    if course in current:
        return {"ok": True, "note": "already added"}
    sets = {(f"{semester}_courses",): current + [course], (f"{semester}_{course}",): {}}
    if _recent(semester):
        sets[(f"{semester}_metadata_{course}",)] = cdata
    doc().update(semester, sets)
    return {"ok": True}


def remove_course(semester: str, course: str) -> dict:
    d = doc().get(semester)
    current = [c for c in d.get(f"{semester}_courses", []) if c != course]
    doc().update(
        semester,
        {(f"{semester}_courses",): current},
        [(f"{semester}_{course}",), (f"{semester}_metadata_{course}",)],
    )
    return {"ok": True}


def select_group(semester: str, course: str, lesson_type: str, group: int | None) -> dict:
    """Pick a group for a lesson type (e.g. הרצאה/תרגול); group=None hides that type."""
    cdata = courses.get_course(semester, course)
    key = courses.hex_lesson_type(lesson_type, course)
    path = (f"{semester}_{course}", key)
    if group is None:
        doc().update(semester, {path: "-"})
        return {"ok": True, "hidden": True}
    match = [s for s in cdata["schedule"] if s["קבוצה"] == group and
             courses.hex_lesson_type(s["סוג"], course) == key]
    if not match:
        raise ValueError(f"No {lesson_type} group {group} in course {course}")
    doc().update(semester, {path: match[0]["מס."]})
    return {"ok": True, "event_id": match[0]["מס."]}


def unselect_group(semester: str, course: str, lesson_type: str) -> dict:
    doc().update(semester, {}, [(f"{semester}_{course}", courses.hex_lesson_type(lesson_type, course))])
    return {"ok": True}


def add_custom_event(semester: str, title: str, start: str, end: str) -> dict:
    """start/end like 2017-01-03T10:00:00+02:00 (the fixed week starting Sunday 2017-01-01)."""
    event_id = int(time.time())
    existing = doc().get(semester).get(f"{semester}_custom_events", {})
    while str(event_id) in existing:
        event_id += 1
    doc().update(semester, {(f"{semester}_custom_events", str(event_id)): {"title": title, "start": start, "end": end}})
    return {"ok": True, "event_id": event_id}


def remove_custom_event(semester: str, event_id: str) -> dict:
    doc().update(semester, {}, [(f"{semester}_custom_events", str(event_id))])
    return {"ok": True}
