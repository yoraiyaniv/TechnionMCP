"""CheeseFork MCP tool definitions, shared by the local and hosted servers."""
from . import courses as cf_courses
from . import service as cf


def register(mcp) -> None:
    @mcp.tool()
    def cheesefork_list_semesters() -> dict:
        """List CheeseFork semesters (e.g. 202601 = winter 2026-27) with start/end dates."""
        return cf_courses.semesters()


    @mcp.tool()
    def cheesefork_search_courses(semester: str, query: str = "", faculty: str = "", limit: int = 20) -> list:
        """Search courses in a semester by number or name (Hebrew), optionally by faculty."""
        return cf_courses.search(semester, query, faculty, limit)


    @mcp.tool()
    def cheesefork_get_course(semester: str, course: str) -> dict:
        """Full course data: syllabus, points, prerequisites, exams, and all lecture/tutorial groups."""
        return cf_courses.get_course(semester, course)


    @mcp.tool()
    def cheesefork_get_schedule(semester: str) -> dict:
        """The user's CheeseFork calendar: courses, chosen groups, custom events, exams, time conflicts."""
        return cf.get_schedule(semester)


    @mcp.tool()
    def cheesefork_add_course(semester: str, course: str) -> dict:
        """Add a course to the user's CheeseFork calendar."""
        return cf.add_course(semester, course)


    @mcp.tool()
    def cheesefork_remove_course(semester: str, course: str) -> dict:
        """Remove a course from the user's CheeseFork calendar."""
        return cf.remove_course(semester, course)


    @mcp.tool()
    def cheesefork_select_group(semester: str, course: str, lesson_type: str, group: int | None) -> dict:
        """Choose a group for a lesson type (Hebrew, e.g. הרצאה or תרגול). group=null hides that type."""
        return cf.select_group(semester, course, lesson_type, group)


    @mcp.tool()
    def cheesefork_unselect_group(semester: str, course: str, lesson_type: str) -> dict:
        """Clear the chosen group for a lesson type."""
        return cf.unselect_group(semester, course, lesson_type)


    @mcp.tool()
    def cheesefork_add_custom_event(semester: str, title: str, start: str, end: str) -> dict:
        """Add a custom event. start/end are ISO times in the fixed week of Sunday 2017-01-01,
        e.g. 2017-01-03T10:00:00+02:00 for Tuesday 10:00."""
        return cf.add_custom_event(semester, title, start, end)


    @mcp.tool()
    def cheesefork_remove_custom_event(semester: str, event_id: str) -> dict:
        """Remove a custom event by the id shown in cheesefork_get_schedule."""
        return cf.remove_custom_event(semester, event_id)
