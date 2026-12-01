"""
Logik Firestorm Tools — Export Operations
"""

from mcp_server.server import mcp, _call


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------

@mcp.tool()
def export_clip(preset_path: str, clip: str = "", library: str = "",
                reel: str = "", folder: str = "", reel_group: str = "",
                destination_path: str = "", foreground: bool = True,
                export_between_marks: bool = False) -> dict:
    """Export a clip using an export preset XML file.

    Args:
        preset_path: Absolute path to an XML export preset file
            (see list_export_presets).
        clip: Clip name.
        library: Library name.
        reel: Reel name.
        folder: Folder name (alternative to reel).
        reel_group: Desktop reel group (for desktop clips).
        destination_path: Existing output directory (required).
        foreground: If True, block until export completes (default: True).
        export_between_marks: Export only between the clip's in and out marks.
    """
    params = {"clip": clip, "preset_path": preset_path, "foreground": foreground,
              "export_between_marks": export_between_marks}
    if library: params["library"] = library
    if reel: params["reel"] = reel
    if folder: params["folder"] = folder
    if reel_group: params["reel_group"] = reel_group
    if destination_path: params["destination_path"] = destination_path
    return _call("export_clip", params)


@mcp.tool()
def list_export_presets() -> dict:
    """List all available export preset XML files.

    Scans Flame's project, shared, user and Autodesk preset directories.
    Returns a list of absolute paths to preset files.
    """
    return _call("list_export_presets")
