"""MCP server exposing read-only Moodle tools."""
from mcp.server.fastmcp import FastMCP

from .auth import load_credentials
from .cheesefork.tools import register as register_cheesefork
from .client import MoodleClient

mcp = FastMCP("technion-moodle")
_client: MoodleClient | None = None


def client() -> MoodleClient:
    global _client
    if _client is None:
        _client = MoodleClient(load_credentials())
    return _client


@mcp.tool()
def get_site_info() -> dict:
    """Return the logged-in user's name, id and the Moodle site info."""
    return client().call("core_webservice_get_site_info")


@mcp.tool()
def list_courses() -> list:
    """List the courses the user is enrolled in."""
    userid = client().call("core_webservice_get_site_info")["userid"]
    return client().call("core_enrol_get_users_courses", userid=userid)


@mcp.tool()
def get_course_contents(course_id: int) -> list:
    """List the sections and activities of a course."""
    return client().call("core_course_get_contents", courseid=course_id)


@mcp.tool()
def get_assignments(course_id: int) -> dict:
    """List assignments (with due dates) for a course."""
    return client().call("mod_assign_get_assignments", **{"courseids[0]": course_id})


@mcp.tool()
def get_upcoming_events() -> dict:
    """List the user's upcoming calendar events."""
    return client().call("core_calendar_get_calendar_upcoming_view")


register_cheesefork(mcp)
