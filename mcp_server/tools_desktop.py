"""
Logik Firestorm Tools — Desktop Operations (reel groups, desktop reels, desktop clips)
"""

from mcp_server.server import mcp, _call


# ---------------------------------------------------------------------------
# Desktop Clip Info
# ---------------------------------------------------------------------------

@mcp.tool()
def get_desktop_clip_info(reel_group: str, reel: str, clip: str) -> dict:
    """Get detailed metadata for a clip on the desktop.

    Args:
        reel_group: Desktop reel group name.
        reel: Reel name within the reel group.
        clip: Clip name.
    Returns:
        Clip metadata including resolution, duration, frame rate, etc.
    """
    return _call("get_desktop_clip_info", {
        "reel_group": reel_group, "reel": reel, "clip": clip,
    })


# ---------------------------------------------------------------------------
# Reel Group Contents
# ---------------------------------------------------------------------------

@mcp.tool()
def get_reel_group_contents(name: str) -> dict:
    """List all reels and their clips inside a desktop reel group.

    Args:
        name: Name of the reel group.
    Returns:
        Reel group with nested reels, each containing clip names.
    """
    return _call("get_reel_group_contents", {"name": name})


# ---------------------------------------------------------------------------
# Create / Rename Desktop Reels
# ---------------------------------------------------------------------------

@mcp.tool()
def create_desktop_reel(reel_group: str, name: str) -> dict:
    """Create a new reel inside a desktop reel group.

    Args:
        reel_group: Name of the reel group.
        name: Name for the new reel.
    """
    return _call("create_desktop_reel", {"reel_group": reel_group, "name": name})


@mcp.tool()
def rename_desktop_reel(reel_group: str, reel: str, new_name: str) -> dict:
    """Rename a reel in a desktop reel group.

    Args:
        reel_group: Name of the reel group.
        reel: Current reel name.
        new_name: New name for the reel.
    """
    return _call("rename_desktop_reel", {
        "reel_group": reel_group, "reel": reel, "new_name": new_name,
    })


@mcp.tool()
def rename_reel_group(name: str, new_name: str) -> dict:
    """Rename a desktop reel group.

    Args:
        name: Current reel group name.
        new_name: New name for the reel group.
    """
    return _call("rename_reel_group", {"name": name, "new_name": new_name})


# ---------------------------------------------------------------------------
# Desktop View
# ---------------------------------------------------------------------------

@mcp.tool()
def set_desktop_reels_view(batch_group: str = "") -> dict:
    """Switch the desktop view to show reels.

    Args:
        batch_group: Optional batch group name to show its reels instead.
    """
    params = {}
    if batch_group: params["batch_group"] = batch_group
    return _call("set_desktop_reels_view", params)


@mcp.tool()
def set_freeform_view(library: str = "") -> dict:
    """Switch the workspace to freeform view.

    Args:
        library: Optional library name to set freeform for.
    """
    params = {}
    if library: params["library"] = library
    return _call("set_freeform_view", params)
