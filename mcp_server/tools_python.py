"""
Logik Firestorm Tools — Python Escape Hatch & Introspection

These tools allow direct Python code execution inside Flame's runtime
and inspection of Flame API objects. Use as an escape hatch when no
specific tool exists for what you need to do.
"""

from mcp_server.server import mcp, _call


# ---------------------------------------------------------------------------
# Run Python
# ---------------------------------------------------------------------------

@mcp.tool()
def run_python(code: str) -> dict:
    """Execute arbitrary Python code inside Flame's Python runtime.

    The code runs on Flame's main thread with these variables available:
    - flame: The flame module
    - _s(): Helper to strip PyAttribute quotes
    - _desktop(): Get current desktop
    - _workspace(): Get current workspace

    Set a variable called 'result' to return data. If not set, returns 'OK'.

    Example:
        code = '''
        clip = _desktop().reel_groups[0].reels[0].clips[0]
        result = {"name": _s(clip.name), "width": int(clip.width)}
        '''
    """
    return _call("run_python", {"code": code})


# ---------------------------------------------------------------------------
# Introspection
# ---------------------------------------------------------------------------

@mcp.tool()
def introspect(path: str = "flame") -> dict:
    """Inspect any Flame API object by dot-path.

    Returns the object's string value and list of available attributes.
    Use this to discover API capabilities at runtime.

    Args:
        path: Dot-separated path from the flame module.
            Examples: 'flame', 'flame.batch', 'flame.timeline',
            'flame.mediahub', 'flame.media_panel'
    """
    return _call("introspect", {"path": path})


@mcp.tool()
def introspect_library(library: str) -> dict:
    """Inspect a library object's available attributes.

    Args:
        library: Library name to inspect.
    """
    return _call("introspect_library", {"library": library})
