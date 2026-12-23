"""Moodle MCP tool definitions, shared by the local and hosted servers."""
import html
import re
from contextvars import ContextVar
from datetime import datetime, timezone

from mcp.server.fastmcp import Image

from . import files
from .auth import load_credentials
from .client import MAX_DOWNLOAD_BYTES as MAX_LINK_BYTES
from .client import MoodleClient, MoodleError

_local: MoodleClient | None = None
# Set per request by the hosted server. When unset (local server), uses the credentials file.
current_client: ContextVar["MoodleClient | NotConnected | None"] = ContextVar("moodle_client", default=None)


class NotConnected:
    """Hosted stand-in for a user who has not connected Moodle: never falls back to server files."""

    def call(self, *args, **kwargs):
        raise RuntimeError("Moodle is not connected for this link. Open the extension and click Connect Moodle.")

    download = call


def client() -> "MoodleClient | NotConnected":
    global _local
    if current_client.get() is not None:
        return current_client.get()
    if _local is None:
        _local = MoodleClient(load_credentials())
    return _local


def _text(value: str | None) -> str:
    """Moodle returns feedback as HTML; the model only needs the words."""
    return html.unescape(re.sub(r"<[^>]+>", " ", value or "")).strip()


def _course_grades(c, userid: int, course: dict) -> dict:
    """One course's grades: the course total, every graded item, and how many items have no grade yet."""
    out = {"course_id": course["id"], "course": course.get("fullname") or course.get("shortname"),
           "course_code": course.get("shortname")}
    try:
        report = c.call("gradereport_user_get_grade_items", courseid=course["id"], userid=userid)
    except MoodleError as e:  # e.g. the teacher hid the grades report; keep the other courses
        return {**out, "error": str(e)}
    items = (report.get("usergrades") or [{}])[0].get("gradeitems", [])
    graded, total, ungraded = [], None, 0
    for it in items:
        shown = it.get("gradeformatted")
        if it.get("gradeishidden") or shown in (None, "", "-"):
            ungraded += 1
            continue
        entry = {"name": it.get("itemname"), "grade": shown, "out_of": it.get("grademax")}
        if it.get("gradedategraded"):
            entry["graded_on"] = datetime.fromtimestamp(it["gradedategraded"], timezone.utc).date().isoformat()
        if _text(it.get("feedback")):
            entry["feedback"] = _text(it["feedback"])
        if it.get("itemtype") == "course":  # Moodle's own total for the course
            total = {"grade": shown, "out_of": it.get("grademax")}
        elif it.get("itemtype") != "category":
            graded.append(entry)
    return {**out, "course_total": total, "graded_items": graded, "items_without_grade": ungraded}


def _iso(ts) -> str | None:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="minutes") if ts else None


def _assignment(c, userid: int, course: dict, a: dict, now: float) -> dict:
    due = a.get("duedate") or 0
    out = {"course_id": course.get("id"), "course": course.get("fullname") or course.get("shortname"),
           "assignment_id": a["id"], "name": a["name"], "due": _iso(due), "cutoff": _iso(a.get("cutoffdate")),
           "opens": _iso(a.get("allowsubmissionsfromdate"))}
    try:
        status = c.call("mod_assign_get_submission_status", assignid=a["id"], userid=userid)
    except MoodleError as e:  # one assignment the user cannot view must not hide the rest
        return {**out, "overdue": None, "status_error": str(e)}
    last = status.get("lastattempt") or {}
    sub = (last.get("submission") or {}).get("status") or "new"
    out["submission_status"] = "not_submitted" if sub == "new" else sub
    out["submitted_on"] = _iso((last.get("submission") or {}).get("timemodified")) if sub == "submitted" else None
    out["grading_status"] = last.get("gradingstatus")
    shown = ((status.get("feedback") or {}).get("gradefordisplay"))
    out["grade"] = _text(shown) or None
    out["overdue"] = bool(due and due < now and sub != "submitted")
    return out


MAX_NOTIFICATIONS, NOTIFICATION_PAGE = 50, 50
MESSAGE_PREVIEW = 600


def _notification_body(n: dict) -> str:
    """Forum mails wrap the post in a breadcrumb header and an unsubscribe footer, between lines of dashes."""
    full = _text(n.get("fullmessage"))
    parts = re.split(r"\n-{20,}\n", full)
    return (parts[1].strip() if len(parts) >= 3 and parts[1].strip() else full) or _text(n.get("text"))


def _notification(n: dict) -> dict:
    text = _notification_body(n)
    return {
        "id": n["id"], "subject": n.get("subject"), "read": bool(n.get("read")),
        "time": datetime.fromtimestamp(n["timecreated"], timezone.utc).isoformat(timespec="minutes"),
        "from_component": n.get("component"), "url": n.get("contexturl"),
        "message": text if len(text) <= MESSAGE_PREVIEW else text[:MESSAGE_PREVIEW] + "…",
    }


def register(mcp, file_links=None) -> None:
    """file_links: the hosted server's download-link service. Without it the link tool is not offered."""
    link_enabled = file_links is not None

    @mcp.tool()
    def moodle_get_site_info() -> dict:
        """Return the logged-in user's name, id and the Moodle site info."""
        return client().call("core_webservice_get_site_info")

    @mcp.tool()
    def moodle_list_courses() -> list:
        """List the Moodle courses the user is enrolled in."""
        userid = client().call("core_webservice_get_site_info")["userid"]
        return client().call("core_enrol_get_users_courses", userid=userid)

    @mcp.tool()
    def moodle_get_course_contents(course_id: int) -> list:
        """List the sections and activities of a Moodle course."""
        return client().call("core_course_get_contents", courseid=course_id)

    @mcp.tool()
    def moodle_get_assignments(course_id: int | None = None) -> list:
        """The user's assignments with the due date and the status of each: submission_status (not_submitted, draft,
        submitted...), grading_status, the grade once released and whether it is overdue. Sorted by due date, those
        without a due date last. Pass course_id for one course, or leave it out for every enrolled course."""
        c = client()
        userid = c.call("core_webservice_get_site_info")["userid"]
        courses = {x["id"]: x for x in c.call("core_enrol_get_users_courses", userid=userid)}
        if course_id is not None and course_id not in courses:
            raise ValueError(f"You are not enrolled in a course with id {course_id}. Use moodle_list_courses.")
        ids = [course_id] if course_id is not None else list(courses)
        if not ids:
            return []
        found = c.call("mod_assign_get_assignments", **{f"courseids[{i}]": v for i, v in enumerate(ids)})
        now = datetime.now(timezone.utc).timestamp()
        out = []
        for co in found.get("courses", []):
            for a in co.get("assignments", []):
                out.append(_assignment(c, userid, courses.get(co["id"], {}), a, now))
        out.sort(key=lambda x: (x["due"] is None, x["due"] or ""))
        return out

    @mcp.tool()
    def moodle_get_upcoming_events() -> dict:
        """List the user's upcoming Moodle calendar events."""
        return client().call("core_calendar_get_calendar_upcoming_view")

    @mcp.tool()
    def moodle_get_grades(course_id: int | None = None) -> list:
        """The user's grades per course: the course total (when Moodle shows one), each graded item with its grade,
        maximum, date and feedback, and how many items have no grade yet. Pass course_id for one course, or leave
        it out for every enrolled course. Totals can be empty when the course does not publish one."""
        userid = client().call("core_webservice_get_site_info")["userid"]
        courses = client().call("core_enrol_get_users_courses", userid=userid)
        if course_id is not None:
            courses = [x for x in courses if x["id"] == course_id]
            if not courses:
                raise ValueError(f"You are not enrolled in a course with id {course_id}. Use moodle_list_courses.")
        return [_course_grades(client(), userid, x) for x in courses]

    @mcp.tool()
    def moodle_get_notifications(k: int = 10, unread_only: bool = False) -> dict:
        """The newest k Moodle notifications (forum posts, grades, assignments), newest first, up to 50. Each has
        its subject, time (UTC), whether it was already read, a link and a preview of the message. Set unread_only to
        skip notifications already read (on the site or in the app). Reading them here does not mark them read."""
        k = max(1, min(k, MAX_NOTIFICATIONS))
        userid = client().call("core_webservice_get_site_info")["userid"]
        found, offset, unread = [], 0, None
        while len(found) < k:
            page = client().call("message_popup_get_popup_notifications", useridto=userid, newestfirst=1,
                                 limit=NOTIFICATION_PAGE, offset=offset)
            unread = page.get("unreadcount", unread)
            batch = page.get("notifications", [])
            found += [n for n in batch if not (unread_only and n.get("read"))]
            if len(batch) < NOTIFICATION_PAGE:
                break
            offset += NOTIFICATION_PAGE
        return {"unread_count": unread, "notifications": [_notification(n) for n in found[:k]]}

    def course_file(c, course_id: int, file_id: str) -> dict:
        f = files.find_file(c.call("core_course_get_contents", courseid=course_id), file_id)
        if f is None:
            raise ValueError(f"No file {file_id!r} in course {course_id}. Use moodle_list_files to get valid ids.")
        return f

    @mcp.tool()
    def moodle_list_files(course_id: int, search: str | None = None, limit: int = 100) -> dict:
        """List the downloadable files of a Moodle course (lecture slides, exercises, documents), each with a
        file_id for the file tools. A course can have hundreds, so use search (matches the file name, activity or
        section name) to narrow them; only the first `limit` are shown, and `total` says how many exist. The result
        also lists the ways to read a file, with what each is good and bad at, so you can choose."""
        out = files.list_files(client().call("core_course_get_contents", courseid=course_id), search, limit)
        return {**out, "ways_to_read_a_file": files.reading_options(link_enabled)}

    @mcp.tool()
    def moodle_get_file(course_id: int, file_id: str, offset: int = 0) -> dict:
        """Read one course file as TEXT (file_id from moodle_list_files). Works for PDF, Word, PowerPoint, HTML and
        plain text or code.
        Good: works in every app, cheap in tokens, long files can be read in pieces. Bad: loses pictures, diagrams,
        formulas and layout; scanned or handwritten PDFs have no text; old .ppt, video and zip are unsupported.
        A long file comes back in pieces of about 30,000 characters: while next_offset is not null, call again with
        offset set to it. If the file cannot be read as text, the answer says which other tool to use instead."""
        c = client()
        f = course_file(c, course_id, file_id)
        info = {"name": f["filename"], "type": f.get("mimetype"), "size_bytes": f.get("filesize")}
        try:
            return {**info, **files.read_window(c.download(f["fileurl"]), f["filename"], f.get("mimetype"), offset)}
        except files.Unreadable as e:
            return {**info, "readable": False, "note": str(e), "try_instead": files.alternatives(f, link_enabled)}

    @mcp.tool(structured_output=False)
    def moodle_get_file_pages(course_id: int, file_id: str, first_page: int = 1, count: int = 3) -> list:
        """See pages of a course PDF as IMAGES (file_id from moodle_list_files).
        Good: shows what a person sees, so handwriting, diagrams, formulas and scanned pages work; works in any app
        that shows images from tools; nothing to download. Bad: PDF only; every page costs many tokens, so ask for
        only the pages you need; at most 5 pages per call (use first_page to continue; the answer gives the total).
        Prefer moodle_get_file when the PDF has real text and the words are what matter."""
        c = client()
        f = course_file(c, course_id, file_id)
        if not files.is_pdf(f):
            return [{"name": f["filename"], "readable": False, "note": "Page images are only available for PDF files.",
                     "try_instead": ["moodle_get_file (text)"] + (["moodle_get_file_link"] if link_enabled else [])}]
        try:
            pages, total = files.render_pages(c.download(f["fileurl"]), first_page, count)
        except files.Unreadable as e:
            return [{"name": f["filename"], "readable": False, "note": str(e)}]
        first = max(1, first_page)
        return [{"name": f["filename"], "total_pages": total, "pages_shown": f"{first}-{first + len(pages) - 1}",
                 "next_first_page": first + len(pages) if first + len(pages) <= total else None},
                *[Image(data=jpeg, format="jpeg") for jpeg in pages]]

    if link_enabled:
        @mcp.tool()
        def moodle_get_file_link(course_id: int, file_id: str) -> dict:
            """Get a private, short-lived DOWNLOAD LINK to the original course file (file_id from moodle_list_files).
            Good: works for any file type, byte-for-byte, with no token cost; you can open it with your own tools.
            Bad: only useful if you can download a URL and keep the file (a shell or code sandbox with web access);
            chat-only apps cannot use it. The link works for 10 minutes and 3 downloads and is a secret: use it
            yourself, do not show it in your answer or send it anywhere. Use it for zip, video, .ppt and other files
            the other tools cannot read, or when you have a computer and want the real file."""
            c = client()
            f = course_file(c, course_id, file_id)
            size = f.get("filesize") or 0
            if size > MAX_LINK_BYTES:
                raise ValueError(f"This file is {size // 1_000_000} MB; links are limited to {MAX_LINK_BYTES // 1_000_000} MB.")
            return {"name": f["filename"], "size_bytes": f.get("filesize"), "type": f.get("mimetype"),
                    **file_links.create(c, f["fileurl"], f["filename"], f.get("mimetype")),
                    "tip": "For example: curl -L -o FILENAME 'URL'. Do not share the link."}
