"""
Logik Firestorm Tools — Libraries, Folders, Reels, Clips, Sequences
"""

from mcp_server.server import mcp, _call, _fetch_frame, Image, BridgeError


# ---------------------------------------------------------------------------
# Libraries
# ---------------------------------------------------------------------------

@mcp.tool()
def get_libraries() -> list:
    """List all libraries in the current workspace."""
    return _call("get_libraries")


@mcp.tool()
def rename_library(name: str, new_name: str) -> dict:
    """Rename a library."""
    return _call("rename_library", {"name": name, "new_name": new_name})


@mcp.tool()
def get_library_contents(library: str) -> dict:
    """Get all contents of a library (folders, reels, sequences, batch groups)."""
    return _call("get_library_contents", {"library": library})


@mcp.tool()
def browse_library(library: str, path: str = "") -> dict:
    """List what is inside a library, or inside a folder, reel group or reel within it.

    Use this to explore a library level by level. It is the only listing that
    shows reel groups and what they hold.

    Args:
        library: Library name.
        path: Where to look, as names separated by slashes, e.g. 'Online Assemble'
            (a reel group) or 'Online Assemble/Sources' (a reel in it). Empty
            for the top of the library.
    Returns folders, reel_groups, reels, sequences, clips and batch_groups at that level.
    The same slash path works as the reel or folder argument of the clip tools.
    """
    params = {"library": library}
    if path: params["path"] = path
    return _call("browse_library", params)


@mcp.tool()
def commit_library(library: str) -> dict:
    """Commit/save changes to a library."""
    return _call("commit_library", {"library": library})


# ---------------------------------------------------------------------------
# Folders
# ---------------------------------------------------------------------------

@mcp.tool()
def get_folders(library: str) -> list:
    """List all folders in a library."""
    return _call("get_folders", {"library": library})


@mcp.tool()
def create_folder(library: str, name: str, parent: str = "") -> dict:
    """Create a new folder inside a library, or inside another folder.

    Args:
        library: Library name.
        name: Name of the new folder.
        parent: Existing folder to create it in, as a slash-separated path
            (e.g. 'IN/plates'). Default: the library itself.
    """
    params = {"library": library, "name": name}
    if parent: params["parent"] = parent
    return _call("create_folder", params)


@mcp.tool()
def get_clips_in_folder(library: str, folder: str) -> list:
    """List clips inside a folder within a library."""
    return _call("get_clips_in_folder", {"library": library, "folder": folder})


# ---------------------------------------------------------------------------
# Reels
# ---------------------------------------------------------------------------

@mcp.tool()
def get_reels(library: str = "") -> list:
    """List reels in a library. If library is omitted the first library is used."""
    params = {}
    if library:
        params["library"] = library
    return _call("get_reels", params)


@mcp.tool()
def create_reel(library: str, name: str) -> dict:
    """Create a new reel inside a library."""
    return _call("create_reel", {"library": library, "name": name})


# ---------------------------------------------------------------------------
# Clips
# ---------------------------------------------------------------------------

@mcp.tool()
def get_clips_in_reel(reel: str, library: str = "") -> list:
    """List clips inside a specific reel. Library name is optional."""
    params = {"reel": reel}
    if library:
        params["library"] = library
    return _call("get_clips_in_reel", params)


@mcp.tool()
def get_clip_info(library: str, clip: str, reel: str = "", folder: str = "") -> dict:
    """Get detailed metadata about a library clip (resolution, duration, bit depth, colour space, etc.).

    Args:
        library: Library name.
        clip: Clip name.
        reel: Reel holding the clip (give reel or folder).
        folder: Folder holding the clip, as a slash-separated path for nested folders.
    """
    params = {"library": library, "clip": clip}
    if reel: params["reel"] = reel
    if folder: params["folder"] = folder
    return _call("get_clip_info", params)


@mcp.tool()
def get_clip_frame(clip: str = "", library: str = "", reel: str = "", folder: str = "",
                   reel_group: str = "", frame: int = -1, width: int = 960):
    """Look at a frame of a clip or sequence: returns the image itself, so you can see it.

    With no clip named, uses the first clip selected in Flame's Media Panel.

    Args:
        clip: Clip or sequence name. Empty for the Media Panel selection.
        library: Library holding it.
        reel: Where it is inside the library: a reel, or a slash path through
            reel groups and reels ('Online Assemble/Sources'). Empty for the top of the library.
        folder: Or a folder path, for clips in folders.
        reel_group: For a clip on the Desktop: its reel group (give reel too, and no library).
        frame: 0-based frame index within the clip. -1 (default) for the middle frame,
            or the first frame if the middle one is black.
        width: Image width in pixels (16 to 3840); the height follows the clip's aspect.

    The frame is read from the framestore as rendered. Timeline effects that are not
    rendered read as black, and the reply says so. Works while the bridge is read-only.
    """
    if clip and reel_group:
        info = _call("get_desktop_clip_info", {"reel_group": reel_group, "reel": reel, "clip": clip})
        node, name, rendered = info.get("node"), info.get("name", clip), info.get("rendered")
    elif clip:
        if not library:
            raise BridgeError("Name the library holding the clip (or the reel_group and reel for a "
                              "Desktop clip), or leave clip empty to use the Media Panel selection.")
        params = {"library": library, "clip": clip}
        if reel: params["reel"] = reel
        if folder: params["folder"] = folder
        info = _call("get_clip_info", params)
        node, name, rendered = info.get("node"), info.get("name", clip), info.get("rendered")
    else:
        selection = [e for e in _call("get_media_panel_selection") if e.get("node")]
        if not selection:
            raise BridgeError("Nothing with frames is selected in Flame's Media Panel. Name a clip instead.")
        node, name, rendered = selection[0]["node"], selection[0]["name"], None
    if not node:
        raise BridgeError(f"'{name}' has no frames to read (no Wiretap node). "
                          "If the bridge was not updated recently, update it and restart Flame.")
    png, read = _fetch_frame(node, frame, width)
    note = (f"{name}: frame {read.get('frame')} of {read.get('frames')} "
            f"(0-based), {read.get('source_width')}x{read.get('source_height')} source, "
            f"shown at {read.get('width')}x{read.get('height')}.")
    if read.get("blank"):
        note += (" Every pixel is black." + (" The clip is not fully rendered, so unrendered effects read as black."
                 if rendered is False else " It may be a black frame, or effects that are not rendered."))
    return [Image(data=png, format="png"), note]


# ---------------------------------------------------------------------------
# Sequences
# ---------------------------------------------------------------------------

@mcp.tool()
def create_sequence(library: str, name: str) -> dict:
    """Create a new sequence inside a library."""
    return _call("create_sequence", {"library": library, "name": name})


@mcp.tool()
def get_sequences(library: str) -> list:
    """List all sequences in a library."""
    return _call("get_sequences", {"library": library})


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------

@mcp.tool()
def find_by_name(name: str) -> list:
    """Search for any Flame object by name across the project."""
    return _call("find_by_name", {"name": name})


# ---------------------------------------------------------------------------
# Rename Containers
# ---------------------------------------------------------------------------

@mcp.tool()
def rename_reel(library: str, reel: str, new_name: str) -> dict:
    """Rename a reel inside a library.

    Args:
        library: Library name containing the reel.
        reel: Current reel name.
        new_name: New name for the reel.
    """
    return _call("rename_reel", {
        "library": library, "reel": reel, "new_name": new_name,
    })


@mcp.tool()
def rename_folder(library: str, folder: str, new_name: str) -> dict:
    """Rename a folder inside a library.

    Args:
        library: Library name containing the folder.
        folder: Current folder name.
        new_name: New name for the folder.
    """
    return _call("rename_folder", {
        "library": library, "folder": folder, "new_name": new_name,
    })


# ---------------------------------------------------------------------------
# Folder Contents (clips + sequences)
# ---------------------------------------------------------------------------

@mcp.tool()
def get_folder_contents(library: str, folder: str) -> dict:
    """Get all sub-folders, reels, and clips inside a library folder.

    Args:
        library: Library name.
        folder: Folder name.
    Returns:
        Dict with 'folders', 'reels', and 'clips' lists.
    """
    return _call("get_folder_contents", {"library": library, "folder": folder})
