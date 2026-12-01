"""
Logik Firestorm Tools — Media Import, MediaHub, Timeline
"""

from mcp_server.server import mcp, _call


# ---------------------------------------------------------------------------
# Media Import
# ---------------------------------------------------------------------------

@mcp.tool()
def import_clip(file_path: str, destination: str = "") -> list:
    """Import a media file or directory into Flame.

    Args:
        file_path: Absolute path to the media file or folder.
        destination: Name of the target folder or reel (optional).
    Returns the names of imported clips.
    """
    params = {"path": file_path}
    if destination:
        params["destination"] = destination
    return _call("import_clip", params)


@mcp.tool()
def list_directory(path: str = "/") -> dict:
    """List the files and folders at a filesystem path, as seen by the Flame workstation.

    Use it to find media before import_clip. Hidden entries are skipped.
    Returns the path, its parent, and entries with name, path, is_dir and size.
    """
    return _call("list_directory", {"path": path})


@mcp.tool()
def reveal_in_finder(path: str) -> dict:
    """Show a file or folder in the macOS Finder on the Flame workstation.

    A folder is opened; a file is selected in its enclosing folder.
    """
    return _call("reveal_in_finder", {"path": path})


# ---------------------------------------------------------------------------
# MediaHub
# ---------------------------------------------------------------------------

@mcp.tool()
def get_mediahub_files_path() -> dict:
    """Get the current MediaHub files browser path."""
    return _call("get_mediahub_files_path")


@mcp.tool()
def set_mediahub_files_path(path: str) -> dict:
    """Set the MediaHub files browser path.

    Args:
        path: Absolute file system path to navigate to.
    """
    return _call("set_mediahub_files_path", {"path": path})


@mcp.tool()
def get_mediahub_archives_path() -> dict:
    """Get the current MediaHub archives path."""
    return _call("get_mediahub_archives_path")


@mcp.tool()
def set_mediahub_archives_path(path: str) -> dict:
    """Set the MediaHub archives path.

    Args:
        path: Absolute file system path for archives.
    """
    return _call("set_mediahub_archives_path", {"path": path})


@mcp.tool()
def get_media_panel_selection() -> list:
    """Get the currently selected entries in the Flame media panel."""
    return _call("get_media_panel_selection")


# ---------------------------------------------------------------------------
# Timeline
# ---------------------------------------------------------------------------

@mcp.tool()
def get_timeline_info() -> dict:
    """Get info about the currently open timeline (type, clip name)."""
    return _call("get_timeline_info")


@mcp.tool()
def get_current_segment() -> dict:
    """Get info about the current segment in the timeline."""
    return _call("get_current_segment")
