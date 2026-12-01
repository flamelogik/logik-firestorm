"""
Logik Firestorm Tools — Sequence & Timeline Operations (create, insert, overwrite, trim, segments)
"""

from mcp_server.server import mcp, _call


# ---------------------------------------------------------------------------
# Sequence Creation
# ---------------------------------------------------------------------------

@mcp.tool()
def create_sequence_in_reel(name: str, reel: str, library: str = "",
                            reel_group: str = "") -> dict:
    """Create a new empty sequence inside a reel.

    Args:
        name: Name for the new sequence.
        reel: Reel name to create the sequence in.
        library: Library name (for library reels).
        reel_group: Desktop reel group name (for desktop reels).
    """
    params = {"name": name, "reel": reel}
    if library: params["library"] = library
    if reel_group: params["reel_group"] = reel_group
    return _call("create_sequence_in_reel", params)


# ---------------------------------------------------------------------------
# Sequence Structure Inspection
# ---------------------------------------------------------------------------

@mcp.tool()
def get_sequence_structure(sequence: str, library: str = "", reel: str = "",
                           folder: str = "", reel_group: str = "") -> dict:
    """Get the full version/track/segment hierarchy of a sequence or clip.

    Returns a nested structure:
      sequence -> versions[] -> tracks[] -> segments[]

    Each segment includes: record_in, record_out, source_in, source_out,
    head, tail, file_path, shot_name, tape_name, and type.

    Args:
        sequence: Name of the sequence (or clip opened as sequence).
        library: Library name.
        reel: Reel name.
        folder: Folder name (alternative to reel).
        reel_group: Desktop reel group name (for desktop sequences).
    """
    params = {"sequence": sequence}
    if library: params["library"] = library
    if reel: params["reel"] = reel
    if folder: params["folder"] = folder
    if reel_group: params["reel_group"] = reel_group
    return _call("get_sequence_structure", params)


@mcp.tool()
def get_segment_info(sequence: str, segment_index: int,
                     library: str = "", reel: str = "", folder: str = "",
                     reel_group: str = "", version_index: int = 0,
                     track_index: int = 0) -> dict:
    """Get detailed metadata for a specific segment in a sequence.

    Args:
        sequence: Sequence name.
        segment_index: 0-based index of the segment on the track.
        version_index: Version index (default 0).
        track_index: Track index (default 0).
    Returns:
        Segment attributes including record_in/out, source_in/out,
        head, tail, file_path, colour_space, bit_depth, duration, etc.
    """
    params = {"sequence": sequence, "segment_index": segment_index,
              "version_index": version_index, "track_index": track_index}
    if library: params["library"] = library
    if reel: params["reel"] = reel
    if folder: params["folder"] = folder
    if reel_group: params["reel_group"] = reel_group
    return _call("get_segment_info", params)


# ---------------------------------------------------------------------------
# Timeline Editing (Insert / Overwrite)
# ---------------------------------------------------------------------------

@mcp.tool()
def timeline_insert(sequence: str, clip: str, position: int = 0,
                    library: str = "", reel: str = "", folder: str = "",
                    reel_group: str = "", version_index: int = 0,
                    track_index: int = 0) -> dict:
    """Insert a clip into a sequence track at a position.

    This pushes existing content forward (ripple insert).

    Args:
        sequence: Target sequence name.
        clip: Source clip name to insert (must be in same library/reel context).
        position: Frame position to insert at (default: 0 = start).
        version_index: Version index (default 0).
        track_index: Track index (default 0).

    Note: The clip param refers to a clip that can be found using the same
    library/reel/folder/reel_group params as the sequence.
    """
    params = {"sequence": sequence, "clip": clip, "position": position,
              "version_index": version_index, "track_index": track_index}
    if library: params["library"] = library
    if reel: params["reel"] = reel
    if folder: params["folder"] = folder
    if reel_group: params["reel_group"] = reel_group
    return _call("timeline_insert", params)


@mcp.tool()
def timeline_overwrite(sequence: str, clip: str, position: int = 0,
                       library: str = "", reel: str = "", folder: str = "",
                       reel_group: str = "", version_index: int = 0,
                       track_index: int = 0) -> dict:
    """Overwrite a clip onto a sequence track at a position.

    This replaces existing content at the position (no ripple).

    Args:
        sequence: Target sequence name.
        clip: Source clip name to overwrite with.
        position: Frame position to start overwrite (default: 0).
        version_index: Version index (default 0).
        track_index: Track index (default 0).
    """
    params = {"sequence": sequence, "clip": clip, "position": position,
              "version_index": version_index, "track_index": track_index}
    if library: params["library"] = library
    if reel: params["reel"] = reel
    if folder: params["folder"] = folder
    if reel_group: params["reel_group"] = reel_group
    return _call("timeline_overwrite", params)


# ---------------------------------------------------------------------------
# Segment Editing (Trim / Slip / Smart Replace)
# ---------------------------------------------------------------------------

@mcp.tool()
def trim_segment_head(sequence: str, segment_index: int, frames: int,
                      library: str = "", reel: str = "", folder: str = "",
                      reel_group: str = "", version_index: int = 0,
                      track_index: int = 0) -> dict:
    """Trim frames from a segment's head (start).

    Positive frames = remove from start, negative = extend start.

    Args:
        sequence: Sequence name.
        segment_index: 0-based segment index.
        frames: Number of frames to trim (positive = shorter, negative = longer).
    """
    params = {"sequence": sequence, "segment_index": segment_index,
              "frames": frames, "version_index": version_index,
              "track_index": track_index}
    if library: params["library"] = library
    if reel: params["reel"] = reel
    if folder: params["folder"] = folder
    if reel_group: params["reel_group"] = reel_group
    return _call("trim_segment_head", params)


@mcp.tool()
def trim_segment_tail(sequence: str, segment_index: int, frames: int,
                      library: str = "", reel: str = "", folder: str = "",
                      reel_group: str = "", version_index: int = 0,
                      track_index: int = 0) -> dict:
    """Trim frames from a segment's tail (end).

    Positive frames = extend end, negative = shorten end.
    Note: trim_tail on still image segments may fail or create gaps.

    Args:
        sequence: Sequence name.
        segment_index: 0-based segment index.
        frames: Number of frames to trim.
    """
    params = {"sequence": sequence, "segment_index": segment_index,
              "frames": frames, "version_index": version_index,
              "track_index": track_index}
    if library: params["library"] = library
    if reel: params["reel"] = reel
    if folder: params["folder"] = folder
    if reel_group: params["reel_group"] = reel_group
    return _call("trim_segment_tail", params)


@mcp.tool()
def slip_segment(sequence: str, segment_index: int, frames: int,
                 library: str = "", reel: str = "", folder: str = "",
                 reel_group: str = "", version_index: int = 0,
                 track_index: int = 0) -> dict:
    """Slip a segment's source content within its edit window.

    Changes source in/out without affecting timeline position or duration.

    Args:
        sequence: Sequence name.
        segment_index: 0-based segment index.
        frames: Frames to slip (positive = slip right, negative = slip left).
    """
    params = {"sequence": sequence, "segment_index": segment_index,
              "frames": frames, "version_index": version_index,
              "track_index": track_index}
    if library: params["library"] = library
    if reel: params["reel"] = reel
    if folder: params["folder"] = folder
    if reel_group: params["reel_group"] = reel_group
    return _call("slip_segment", params)


@mcp.tool()
def smart_replace_segment(sequence: str, segment_index: int, clip: str,
                          library: str = "", reel: str = "", folder: str = "",
                          reel_group: str = "", version_index: int = 0,
                          track_index: int = 0) -> dict:
    """Smart-replace a segment with a new clip.

    Replaces the segment's source while maintaining timing.

    Args:
        sequence: Sequence name.
        segment_index: 0-based segment index.
        clip: Name of the replacement clip.
    """
    params = {"sequence": sequence, "segment_index": segment_index,
              "clip": clip, "version_index": version_index,
              "track_index": track_index}
    if library: params["library"] = library
    if reel: params["reel"] = reel
    if folder: params["folder"] = folder
    if reel_group: params["reel_group"] = reel_group
    return _call("smart_replace_segment", params)


# ---------------------------------------------------------------------------
# Segment Effects
# ---------------------------------------------------------------------------

@mcp.tool()
def create_segment_effect(sequence: str, segment_index: int, effect_type: str,
                          sub_type: str = "", library: str = "", reel: str = "",
                          folder: str = "", reel_group: str = "",
                          version_index: int = 0, track_index: int = 0) -> dict:
    """Add a Timeline FX effect to a segment.

    Args:
        sequence: Sequence name.
        segment_index: 0-based segment index.
        effect_type: Effect type name (e.g., 'Blur', 'Colour Correct').
        sub_type: Optional sub-type (e.g., 'Image' for Blur).
    """
    params = {"sequence": sequence, "segment_index": segment_index,
              "effect_type": effect_type, "version_index": version_index,
              "track_index": track_index}
    if sub_type: params["sub_type"] = sub_type
    if library: params["library"] = library
    if reel: params["reel"] = reel
    if folder: params["folder"] = folder
    if reel_group: params["reel_group"] = reel_group
    return _call("create_segment_effect", params)


@mcp.tool()
def get_segment_effects(sequence: str, segment_index: int,
                        library: str = "", reel: str = "", folder: str = "",
                        reel_group: str = "", version_index: int = 0,
                        track_index: int = 0) -> dict:
    """List effects applied to a segment."""
    params = {"sequence": sequence, "segment_index": segment_index,
              "version_index": version_index, "track_index": track_index}
    if library: params["library"] = library
    if reel: params["reel"] = reel
    if folder: params["folder"] = folder
    if reel_group: params["reel_group"] = reel_group
    return _call("get_segment_effects", params)


@mcp.tool()
def get_segment_effect_types(sequence: str, segment_index: int,
                             library: str = "", reel: str = "", folder: str = "",
                             reel_group: str = "", version_index: int = 0,
                             track_index: int = 0) -> dict:
    """Get available Timeline FX types for a segment."""
    params = {"sequence": sequence, "segment_index": segment_index,
              "version_index": version_index, "track_index": track_index}
    if library: params["library"] = library
    if reel: params["reel"] = reel
    if folder: params["folder"] = folder
    if reel_group: params["reel_group"] = reel_group
    return _call("get_segment_effect_types", params)
