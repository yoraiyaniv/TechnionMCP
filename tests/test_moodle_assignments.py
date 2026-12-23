import pytest
from mcp.server.fastmcp import FastMCP

from technion_mcp import moodle_tools
from technion_mcp.client import MoodleError, TokenExpired

PAST, FUTURE = 1_700_000_000, 4_100_000_000  # 2023 and 2099
COURSES = [{"id": 1, "fullname": "Algebra"}, {"id": 2, "fullname": "Physics"}]
ASSIGNMENTS = {"courses": [
    {"id": 1, "assignments": [{"id": 10, "name": "HW1", "duedate": PAST}, {"id": 11, "name": "HW2", "duedate": FUTURE}]},
    {"id": 2, "assignments": [{"id": 20, "name": "Lab", "duedate": 0}, {"id": 21, "name": "Quiz", "duedate": PAST}]},
]}


def status(sub, grading="notgraded", grade=None):
    out = {"lastattempt": {"submission": {"status": sub, "timemodified": PAST}, "gradingstatus": grading}}
    if grade:
        out["feedback"] = {"gradefordisplay": grade}
    return out


class Fake:
    def __init__(self, statuses):
        self.statuses, self.asked = statuses, []

    def call(self, function, **p):
        if function == "core_webservice_get_site_info":
            return {"userid": 7}
        if function == "core_enrol_get_users_courses":
            return COURSES
        if function == "mod_assign_get_assignments":
            self.asked.append(sorted(p.values()))
            keep = set(p.values())
            return {"courses": [c for c in ASSIGNMENTS["courses"] if c["id"] in keep]}
        assert function == "mod_assign_get_submission_status" and p["userid"] == 7
        s = self.statuses[p["assignid"]]
        if isinstance(s, Exception):
            raise s
        return s


def run(statuses, **args):
    mcp = FastMCP("t")
    moodle_tools.register(mcp)
    fake = Fake(statuses)
    token = moodle_tools.current_client.set(fake)
    try:
        return mcp._tool_manager.get_tool("moodle_get_assignments").fn(**args), fake
    finally:
        moodle_tools.current_client.reset(token)


ALL = {10: status("submitted", "released", "90.00 / 100.00"), 11: status("new"), 20: status("new"), 21: status("draft")}


def test_status_due_date_and_order():
    out, fake = run(ALL)
    assert [a["name"] for a in out] == ["HW1", "Quiz", "HW2", "Lab"]  # by due date, no due date last
    by = {a["name"]: a for a in out}
    assert by["HW1"]["submission_status"] == "submitted" and by["HW1"]["grading_status"] == "released"
    assert by["HW1"]["grade"] == "90.00 / 100.00" and by["HW1"]["overdue"] is False
    assert by["HW1"]["due"].startswith("2023-11-14") and by["HW1"]["course"] == "Algebra"
    assert by["HW2"]["submission_status"] == "not_submitted" and by["HW2"]["overdue"] is False  # due in 2099
    assert by["Quiz"]["submission_status"] == "draft" and by["Quiz"]["overdue"] is True  # a draft is not handed in
    assert by["Lab"]["due"] is None and by["Lab"]["overdue"] is False
    assert fake.asked == [[1, 2]]  # all courses in a single call


def test_single_course_and_unknown_course():
    out, fake = run(ALL, course_id=2)
    assert {a["name"] for a in out} == {"Lab", "Quiz"} and fake.asked == [[2]]
    with pytest.raises(ValueError, match="moodle_list_courses"):
        run(ALL, course_id=99)


def test_one_unreadable_assignment_does_not_hide_the_rest_but_expired_login_does_raise():
    out, _ = run({**ALL, 11: MoodleError("nopermissions: no")})
    bad = next(a for a in out if a["name"] == "HW2")
    assert "nopermissions" in bad["status_error"] and bad["overdue"] is None and len(out) == 4
    with pytest.raises(TokenExpired):
        run({**ALL, 10: TokenExpired("expired")})
