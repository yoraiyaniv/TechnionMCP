"""Moodle MCP tool definitions, shared by the local and hosted servers."""
from contextvars import ContextVar

from .auth import load_credentials
from .client import MoodleClient

_local: MoodleClient | None = None
# Set per request by the hosted server. When unset (local server), uses the credentials file.
current_client: ContextVar["MoodleClient | NotConnected | None"] = ContextVar("moodle_client", default=None)


class NotConnected:
    """Hosted stand-in for a user who has not connected Moodle: never falls back to server files."""

    def call(self, *args, **kwargs):
        raise RuntimeError("Moodle is not connected for this link. Open the extension and click Connect Moodle.")


def client() -> "MoodleClient | NotConnected":
    global _local
    if current_client.get() is not None:
        return current_client.get()
    if _local is None:
        _local = MoodleClient(load_credentials())
    return _local


def register(mcp) -> None:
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
    def moodle_get_assignments(course_id: int) -> dict:
        """List assignments (with due dates) for a Moodle course."""
        return client().call("mod_assign_get_assignments", **{"courseids[0]": course_id})

    @mcp.tool()
    def moodle_get_upcoming_events() -> dict:
        """List the user's upcoming Moodle calendar events."""
        return client().call("core_calendar_get_calendar_upcoming_view")
