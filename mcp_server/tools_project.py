"""
Logik Firestorm Tools — Project, Workspace, Desktop
"""

from mcp_server.server import mcp, _call


# ---------------------------------------------------------------------------
# Project
# ---------------------------------------------------------------------------

@mcp.tool()
def get_projects() -> list:
    """List projects available in Flame."""
    return _call("get_projects")


@mcp.tool()
def get_current_project() -> dict:
    """Return the name and nickname of the currently open Flame project."""
    return _call("get_current_project")


@mcp.tool()
def get_project_details() -> dict:
    """Get comprehensive details about the current project including name,
    nickname, description, folder paths, and workspace count."""
    return _call("get_project_details")


@mcp.tool()
def commit_project() -> dict:
    """Save/commit the current project state."""
    return _call("commit_project")


@mcp.tool()
def get_context_variables() -> dict:
    """Get the project's context variables (custom key-value metadata)."""
    return _call("get_context_variables")


@mcp.tool()
def set_context_variable(key: str, value: str) -> dict:
    """Set a project context variable."""
    return _call("set_context_variable", {"key": key, "value": value})


# ---------------------------------------------------------------------------
# Workspace
# ---------------------------------------------------------------------------

@mcp.tool()
def get_current_workspace() -> dict:
    """Return info about the current workspace."""
    return _call("get_current_workspace")


@mcp.tool()
def create_library(name: str) -> dict:
    """Create a new library in the current workspace."""
    return _call("create_library", {"name": name})


# ---------------------------------------------------------------------------
# Desktop
# ---------------------------------------------------------------------------

@mcp.tool()
def get_current_desktop() -> dict:
    """Return info about the current desktop."""
    return _call("get_current_desktop")


@mcp.tool()
def get_desktop_reel_groups() -> list:
    """List all reel groups on the current desktop."""
    return _call("get_desktop_reel_groups")


@mcp.tool()
def create_reel_group(name: str, library_name: str = "") -> dict:
    """Create a new reel group. If library_name is provided, creates inside that library; otherwise creates on the desktop."""
    return _call("create_reel_group", {"name": name, "library_name": library_name})


@mcp.tool()
def save_desktop() -> dict:
    """Save the current desktop state."""
    return _call("save_desktop")


@mcp.tool()
def clear_desktop() -> dict:
    """Clear all items from the current desktop. Use with caution."""
    return _call("clear_desktop")
