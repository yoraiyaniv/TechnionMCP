"""Local MCP server: Moodle and CheeseFork tools."""
from mcp.server.fastmcp import FastMCP

from .cheesefork.tools import register as register_cheesefork
from .moodle_tools import register as register_moodle

mcp = FastMCP("technion-moodle")
register_moodle(mcp)
register_cheesefork(mcp)
