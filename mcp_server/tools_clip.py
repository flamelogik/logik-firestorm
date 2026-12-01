"""
Logik Firestorm Tools — Clip Operations (duplicate, reformat, copy, move, color, marks, render)
"""

from mcp_server.server import mcp, _call


# ---------------------------------------------------------------------------
# Duplicate / Delete
# ---------------------------------------------------------------------------

@mcp.tool()
def duplicate_clip(clip: str, library: str = "", reel: str = "", folder: str = "",
                   reel_group: str = "", new_name: str = "") -> dict:
    """Duplicate a clip in-place within the same container.

    Args:
        clip: Name of the clip to duplicate.
        library: Library name (for library clips).
        reel: Reel name (for library or desktop clips).
        folder: Folder name (for library clips in folders).
        reel_group: Desktop reel group name (for desktop clips).
        new_name: Optional name for the duplicate.
    """
    params = {"clip": clip}
    if library: params["library"] = library
    if reel: params["reel"] = reel
    if folder: params["folder"] = folder
    if reel_group: params["reel_group"] = reel_group
    if new_name: params["new_name"] = new_name
    return _call("duplicate_clip", params)


@mcp.tool()
def delete_object(clip: str = "", library: str = "", reel: str = "",
                  folder: str = "", reel_group: str = "",
                  batch_group: str = "") -> dict:
    """Delete any Flame object (clip, reel, folder, or batch group).

    Provide enough params to identify the object:
    - Clip: library+reel+clip or reel_group+reel+clip
    - Reel: library+reel (without clip)
    - Folder: library+folder (without clip)
    - Batch group: batch_group name only
    """
    params = {}
    if clip: params["clip"] = clip
    if library: params["library"] = library
    if reel: params["reel"] = reel
    if folder: params["folder"] = folder
    if reel_group: params["reel_group"] = reel_group
    if batch_group: params["batch_group"] = batch_group
    return _call("delete_object", params)


# ---------------------------------------------------------------------------
# Reformat / Resize
# ---------------------------------------------------------------------------

@mcp.tool()
def reformat_clip(clip: str, library: str = "", reel: str = "", folder: str = "",
                  reel_group: str = "", width: int = 0, height: int = 0,
                  resize_mode: str = "") -> dict:
    """Reformat/resize a clip to new dimensions.

    Args:
        clip: Clip name.
        library: Library name (for library clips).
        reel: Reel name.
        folder: Folder name (alternative to reel).
        reel_group: Desktop reel group (for desktop clips).
        width: New width in pixels.
        height: New height in pixels.
        resize_mode: How to handle aspect ratio mismatch.
            Options: 'Letterbox', 'Crop Edges', 'Fill', 'Centre'.
    """
    params = {"clip": clip}
    if library: params["library"] = library
    if reel: params["reel"] = reel
    if folder: params["folder"] = folder
    if reel_group: params["reel_group"] = reel_group
    if width: params["width"] = width
    if height: params["height"] = height
    if resize_mode: params["resize_mode"] = resize_mode
    return _call("reformat_clip", params)


# ---------------------------------------------------------------------------
# Copy / Move
# ---------------------------------------------------------------------------

@mcp.tool()
def copy_clip(clip: str, library: str = "", reel: str = "", folder: str = "",
              reel_group: str = "", dest_library: str = "", dest_reel: str = "",
              dest_folder: str = "", dest_reel_group: str = "") -> dict:
    """Copy a clip to another container (reel, folder, or desktop reel).

    Source params: library+reel+clip or reel_group+reel+clip.
    Dest params: dest_library+dest_reel/dest_folder or dest_reel_group+dest_reel.
    """
    params = {"clip": clip}
    if library: params["library"] = library
    if reel: params["reel"] = reel
    if folder: params["folder"] = folder
    if reel_group: params["reel_group"] = reel_group
    if dest_library: params["dest_library"] = dest_library
    if dest_reel: params["dest_reel"] = dest_reel
    if dest_folder: params["dest_folder"] = dest_folder
    if dest_reel_group: params["dest_reel_group"] = dest_reel_group
    return _call("copy_clip", params)


@mcp.tool()
def move_clip(clip: str, library: str = "", reel: str = "", folder: str = "",
              reel_group: str = "", dest_library: str = "", dest_reel: str = "",
              dest_folder: str = "", dest_reel_group: str = "") -> dict:
    """Move a clip to another container (removes from source).

    Source params: library+reel+clip or reel_group+reel+clip.
    Dest params: dest_library+dest_reel/dest_folder or dest_reel_group+dest_reel.
    """
    params = {"clip": clip}
    if library: params["library"] = library
    if reel: params["reel"] = reel
    if folder: params["folder"] = folder
    if reel_group: params["reel_group"] = reel_group
    if dest_library: params["dest_library"] = dest_library
    if dest_reel: params["dest_reel"] = dest_reel
    if dest_folder: params["dest_folder"] = dest_folder
    if dest_reel_group: params["dest_reel_group"] = dest_reel_group
    return _call("move_clip", params)


# ---------------------------------------------------------------------------
# Open as Sequence / Start Frame
# ---------------------------------------------------------------------------

@mcp.tool()
def open_clip_as_sequence(clip: str, library: str = "", reel: str = "",
                          folder: str = "", reel_group: str = "") -> dict:
    """Open a clip as a sequence for timeline editing.

    This mutates the clip into a PySequence. The clip will move from
    reel.clips to reel.sequences. Use get_sequence_structure to inspect.
    """
    params = {"clip": clip}
    if library: params["library"] = library
    if reel: params["reel"] = reel
    if folder: params["folder"] = folder
    if reel_group: params["reel_group"] = reel_group
    return _call("open_clip_as_sequence", params)


@mcp.tool()
def change_clip_start_frame(clip: str, frame: int, library: str = "",
                            reel: str = "", folder: str = "",
                            reel_group: str = "") -> dict:
    """Change a clip's start frame number.

    Args:
        clip: Clip name.
        frame: New start frame number.
    """
    params = {"clip": clip, "frame": frame}
    if library: params["library"] = library
    if reel: params["reel"] = reel
    if folder: params["folder"] = folder
    if reel_group: params["reel_group"] = reel_group
    return _call("change_clip_start_frame", params)


# ---------------------------------------------------------------------------
# Color / Bit Depth
# ---------------------------------------------------------------------------

@mcp.tool()
def set_clip_bit_depth(clip: str, bit_depth: int, library: str = "",
                       reel: str = "", folder: str = "",
                       reel_group: str = "") -> dict:
    """Reformat a clip to a new bit depth, keeping its resolution.

    Args:
        clip: Clip name.
        bit_depth: 8, 10, 12, 16 or 32.
    """
    params = {"clip": clip, "bit_depth": bit_depth}
    if library: params["library"] = library
    if reel: params["reel"] = reel
    if folder: params["folder"] = folder
    if reel_group: params["reel_group"] = reel_group
    return _call("set_clip_bit_depth", params)


# ---------------------------------------------------------------------------
# Marks
# ---------------------------------------------------------------------------

@mcp.tool()
def set_clip_in_mark(clip: str, frame: int, library: str = "", reel: str = "",
                     folder: str = "", reel_group: str = "") -> dict:
    """Set a clip's in mark (mark in-point for playback/export).

    Args:
        clip: Clip name.
        frame: Frame number for the in mark.
    """
    params = {"clip": clip, "frame": frame}
    if library: params["library"] = library
    if reel: params["reel"] = reel
    if folder: params["folder"] = folder
    if reel_group: params["reel_group"] = reel_group
    return _call("set_clip_in_mark", params)


@mcp.tool()
def set_clip_out_mark(clip: str, frame: int, library: str = "", reel: str = "",
                      folder: str = "", reel_group: str = "") -> dict:
    """Set a clip's out mark (mark out-point for playback/export).

    Args:
        clip: Clip name.
        frame: Frame number for the out mark.
    """
    params = {"clip": clip, "frame": frame}
    if library: params["library"] = library
    if reel: params["reel"] = reel
    if folder: params["folder"] = folder
    if reel_group: params["reel_group"] = reel_group
    return _call("set_clip_out_mark", params)


# ---------------------------------------------------------------------------
# Render / Cache
# ---------------------------------------------------------------------------

@mcp.tool()
def render_clip(clip: str, library: str = "", reel: str = "", folder: str = "",
                reel_group: str = "", render_mode: str = "",
                render_option: str = "", render_quality: str = "",
                effect_type: str = "") -> dict:
    """Render Timeline FX or Batch FX on a clip.

    Args:
        clip: Clip name.
        render_mode: e.g., 'All'. Optional.
        render_option: e.g., 'Burn'. Optional.
        render_quality: e.g., 'Proxy Resolution'. Optional.
        effect_type: e.g., 'Batch FX'. Optional.
    """
    params = {"clip": clip}
    if library: params["library"] = library
    if reel: params["reel"] = reel
    if folder: params["folder"] = folder
    if reel_group: params["reel_group"] = reel_group
    if render_mode: params["render_mode"] = render_mode
    if render_option: params["render_option"] = render_option
    if render_quality: params["render_quality"] = render_quality
    if effect_type: params["effect_type"] = effect_type
    return _call("render_clip", params)


@mcp.tool()
def is_clip_rendered(clip: str, library: str = "", reel: str = "",
                     folder: str = "", reel_group: str = "") -> dict:
    """Check if a clip's effects are rendered."""
    params = {"clip": clip}
    if library: params["library"] = library
    if reel: params["reel"] = reel
    if folder: params["folder"] = folder
    if reel_group: params["reel_group"] = reel_group
    return _call("is_clip_rendered", params)


@mcp.tool()
def flush_clip_renders(clip: str, library: str = "", reel: str = "",
                       folder: str = "", reel_group: str = "") -> dict:
    """Flush (discard) the rendered media for a clip's effects.

    The effects stay on the clip and can be rendered again.
    """
    params = {"clip": clip}
    if library: params["library"] = library
    if reel: params["reel"] = reel
    if folder: params["folder"] = folder
    if reel_group: params["reel_group"] = reel_group
    return _call("flush_clip_renders", params)


@mcp.tool()
def cache_clip_media(clip: str, library: str = "", reel: str = "",
                     folder: str = "", reel_group: str = "") -> dict:
    """Cache a clip's source media to the project's media storage."""
    params = {"clip": clip}
    if library: params["library"] = library
    if reel: params["reel"] = reel
    if folder: params["folder"] = folder
    if reel_group: params["reel_group"] = reel_group
    return _call("cache_clip_media", params)


# ---------------------------------------------------------------------------
# Rename / File path (library clips)
# ---------------------------------------------------------------------------

@mcp.tool()
def rename_clip(library: str, clip: str, new_name: str,
                reel: str = "", folder: str = "") -> dict:
    """Rename a clip in a library reel or folder.

    Args:
        library: Library name.
        clip: Current clip name.
        new_name: New clip name.
        reel: Reel holding the clip (give reel or folder).
        folder: Folder holding the clip (give reel or folder).
    """
    params = {"library": library, "clip": clip, "new_name": new_name}
    if reel: params["reel"] = reel
    if folder: params["folder"] = folder
    return _call("rename_clip", params)


@mcp.tool()
def get_clip_file_path(library: str, clip: str, reel: str = "", folder: str = "") -> dict:
    """Get the filesystem path of the source media behind a library clip.

    Returns the path of the clip's first segment; file_path is empty if the
    clip has no file on disk.

    Args:
        library: Library name.
        clip: Clip name.
        reel: Reel holding the clip (give reel or folder).
        folder: Folder holding the clip (give reel or folder).
    """
    params = {"library": library, "clip": clip}
    if reel: params["reel"] = reel
    if folder: params["folder"] = folder
    return _call("get_clip_file_path", params)


# ---------------------------------------------------------------------------
# Markers
# ---------------------------------------------------------------------------

@mcp.tool()
def create_marker(frame: int, clip: str = "", sequence: str = "",
                  library: str = "", reel: str = "", folder: str = "",
                  reel_group: str = "", name: str = "",
                  comment: str = "") -> dict:
    """Create a marker on a clip or sequence at the specified frame.

    Args:
        frame: Frame number for the marker.
        clip: Clip name (or sequence for sequence markers).
        name: Optional marker name.
        comment: Optional marker comment.
    """
    params = {"frame": frame}
    if clip: params["clip"] = clip
    if sequence: params["sequence"] = sequence
    if library: params["library"] = library
    if reel: params["reel"] = reel
    if folder: params["folder"] = folder
    if reel_group: params["reel_group"] = reel_group
    if name: params["name"] = name
    if comment: params["comment"] = comment
    return _call("create_marker", params)


@mcp.tool()
def get_markers(clip: str = "", sequence: str = "", library: str = "",
                reel: str = "", folder: str = "", reel_group: str = "") -> dict:
    """Get all markers on a clip or sequence."""
    params = {}
    if clip: params["clip"] = clip
    if sequence: params["sequence"] = sequence
    if library: params["library"] = library
    if reel: params["reel"] = reel
    if folder: params["folder"] = folder
    if reel_group: params["reel_group"] = reel_group
    return _call("get_markers", params)
