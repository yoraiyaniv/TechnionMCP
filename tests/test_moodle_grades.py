import pytest
from mcp.server.fastmcp import FastMCP

from technion_mcp import moodle_tools
from technion_mcp.client import MoodleError, TokenExpired

COURSES = [{"id": 1, "fullname": "Algebra", "shortname": "A.200"}, {"id": 2, "fullname": "Physics", "shortname": "P.200"}]


def item(name, shown, itemtype="mod", **extra):
    return {"itemname": name, "itemtype": itemtype, "gradeformatted": shown, "grademax": 100, "feedback": "", **extra}


class FakeMoodle:
    def __init__(self, reports):
        self.reports = reports

    def call(self, function, **params):
        if function == "core_webservice_get_site_info":
            return {"userid": 7}
        if function == "core_enrol_get_users_courses":
            return COURSES
        assert function == "gradereport_user_get_grade_items" and params["userid"] == 7
        report = self.reports[params["courseid"]]
        if isinstance(report, Exception):
            raise report
        return {"usergrades": [{"gradeitems": report}]}


@pytest.fixture
def grades(monkeypatch):
    def run(reports, **args):
        mcp = FastMCP("t")
        moodle_tools.register(mcp)
        token = moodle_tools.current_client.set(FakeMoodle(reports))
        try:
            return mcp._tool_manager.get_tool("moodle_get_grades").fn(**args)
        finally:
            moodle_tools.current_client.reset(token)
    return run


def test_graded_items_total_and_ungraded_count(grades):
    report = [
        item("HW1", "90.00", gradedategraded=1796390991, feedback="<p>Nice &amp; clean</p>"),
        item("HW2", "-"),
        item("Hidden", "50.00", gradeishidden=True),
        item("Category", "88.00", itemtype="category"),
        item("Course total", "91.50", itemtype="course"),
    ]
    out = grades({1: report, 2: []}, course_id=1)
    assert len(out) == 1
    c = out[0]
    assert (c["course_id"], c["course"], c["course_code"]) == (1, "Algebra", "A.200")
    assert c["course_total"] == {"grade": "91.50", "out_of": 100}
    assert c["graded_items"] == [
        {"name": "HW1", "grade": "90.00", "out_of": 100, "graded_on": "2026-12-04", "feedback": "Nice & clean"}
    ]
    assert c["items_without_grade"] == 2  # the ungraded one and the hidden one


def test_no_course_id_returns_every_course_and_missing_total_is_none(grades):
    out = grades({1: [item("HW1", "100.00")], 2: [item("Course total", "-", itemtype="course")]})
    assert [c["course_id"] for c in out] == [1, 2]
    assert out[1]["course_total"] is None and out[1]["graded_items"] == [] and out[1]["items_without_grade"] == 1


def test_one_hidden_report_does_not_hide_the_other_courses(grades):
    out = grades({1: MoodleError("nopermissions: no"), 2: [item("Lab", "80.00")]})
    assert "nopermissions" in out[0]["error"] and "graded_items" not in out[0]
    assert out[1]["graded_items"][0]["grade"] == "80.00"


def test_expired_login_is_not_swallowed(grades):
    with pytest.raises(TokenExpired):
        grades({1: TokenExpired("expired"), 2: []})


def test_unknown_course_id_is_a_clear_error(grades):
    with pytest.raises(ValueError, match="moodle_list_courses"):
        grades({1: [], 2: []}, course_id=99)
