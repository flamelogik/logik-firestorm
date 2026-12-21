"""
Logik Firestorm Tools — Python Escape Hatch & Introspection

These tools allow direct Python code execution inside Flame's runtime
and inspection of Flame API objects. Use as an escape hatch when no
specific tool exists for what you need to do.
"""

from pathlib import Path

from mcp_server.server import mcp, _call

GUIDE_PATH = Path(__file__).with_name("flame_api_guide.md")


# ---------------------------------------------------------------------------
# Run Python
# ---------------------------------------------------------------------------

@mcp.tool()
def run_python(code: str, timeout: float | None = None) -> dict:
    """Execute arbitrary Python code inside Flame's Python runtime.

    The code runs on Flame's main thread with these variables available:
    - flame: The flame module
    - _s(): Helper to strip PyAttribute quotes
    - _desktop(): Get current desktop
    - _workspace(): Get current workspace

    Set a variable called 'result' to return data. If not set, returns 'OK'.
    Returns {"ok": true, "result": ..., "stdout": ...}; stdout holds what the code
    printed, when it printed anything. Code that fails raises an error saying what went
    wrong, the line in the code, and what it printed before.

    Read flame_api_guide before writing Flame code, and look calls up with search_api
    or introspect: the guide lists traps the API's own docs don't mention.

    Args:
        code: Python source to run.
        timeout: Optional seconds (at most 115) after which the code is stopped. It is
            checked between lines of the code, so it stops loops but not one long call
            into Flame, nor code that catches it with a bare "except:" (that is then
            reported as an error). Without it, code can hold Flame for the bridge's
            120 s limit.

    Example:
        code = '''
        clip = _desktop().reel_groups[0].reels[0].clips[0]
        result = {"name": _s(clip.name), "width": int(clip.width)}
        '''
    """
    params = {"code": code}
    if timeout is not None:
        params["timeout"] = timeout
    return _call("run_python", params)


# ---------------------------------------------------------------------------
# Introspection
# ---------------------------------------------------------------------------

@mcp.tool()
def introspect(path: str = "flame") -> dict:
    """Inspect any Flame API object by dot-path, with its documentation.

    Read from the running Flame, so it matches that Flame version exactly. Returns the
    object's kind (class, method, property, value), its signature and docstring, and,
    for a module, a class or an object, its members, each with its kind, signature and
    a one-line summary. Methods' signatures name each argument's type and default.
    For one member's full docstring, give its path: 'flame.PyBatch.create_node'.

    Args:
        path: Dot-separated path from the flame module.
            Examples: 'flame', 'flame.batch', 'flame.PyClip',
            'flame.PyClip.render', 'flame.batch.create_node'
    """
    return _call("introspect", {"path": path})


@mcp.tool()
def introspect_library(library: str) -> dict:
    """Inspect a library object's available attributes.

    Args:
        library: Library name to inspect.
    """
    return _call("introspect_library", {"library": library})


@mcp.tool()
def search_api(query: str, limit: int = 30) -> dict:
    """Search Flame's Python API: class, function, method and property names, their
    signatures and their docstrings, read from the running Flame.

    Every word of the query must appear; names that match come first. Follow up with
    introspect on a result's path for its full docstring.

    Args:
        query: Words to find, e.g. 'render', 'batch group', 'colour space'.
        limit: At most this many results (1 to 200).
    """
    return _call("search_api", {"query": query, "limit": limit})


@mcp.tool()
def flame_api_guide() -> str:
    """Practical notes on Flame's Python API: traps its docstrings don't mention
    (PyAttribute values, calls that report success without working, the order some
    attributes must be set in, how to render chosen nodes, ...). Read it before writing
    run_python code. Needs no Flame: it ships with this server."""
    return GUIDE_PATH.read_text(encoding="utf-8")

