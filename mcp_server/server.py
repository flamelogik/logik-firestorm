#!/usr/bin/env python3
"""
Logik Firestorm Server
Logik Firestorm: connects an AI assistant (via MCP) to a running Autodesk Flame
through the firestorm_bridge HTTP bridge on localhost (ports 9876-9890).

Architecture:
  - _find_bridge() scans ports to locate the running bridge
  - _call(action, params) posts to the bridge and returns the result
  - Tools are organized in separate modules, imported at the bottom
"""

import os
import time
import httpx
import json
try:   # mcp 2.x
    from mcp.server.mcpserver import MCPServer, Image
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:   # mcp 1.x
    from mcp.server.fastmcp import FastMCP as MCPServer, Image
    from mcp.server.fastmcp.exceptions import ToolError


class BridgeError(ToolError):
    """A failure to report to the assistant as is. mcp 2.x hides the text of any other exception."""

BRIDGE_PORT_RANGE = range(9876, 9891)
TIMEOUT = 120.0
# Written by the bridge on first start; FIRESTORM_TOKEN overrides it
TOKEN_PATH = os.path.join(os.path.expanduser("~"), ".logik_firestorm", "token")

mcp = MCPServer(
    "Logik Firestorm",
    instructions=(
        "You are connected to a live Autodesk Flame instance via a local bridge (Logik Firestorm). "
        "You can manage projects, workspaces, libraries, folders, reels, clips, sequences, "
        "batch groups, batch nodes, media import/export, timeline editing (insert, overwrite, "
        "trim, slip, smart replace), segment effects, markers, clip operations (duplicate, "
        "copy, move, reformat, colour space, bit depth, render), desktop reel management, "
        "export with presets, console messages, and more. Use run_python for anything not "
        "covered by a specific tool. All Flame API calls run safely on Flame's main thread. "
        "The user can switch the bridge to read-only (flame_status shows read_only). While it "
        "is on, only reads work and anything that would change Flame, run_python and "
        "execute_command included, is refused. When that happens, say what you were about to "
        "do and ask the user to switch read-only off; never switch it off or work around it "
        "yourself (for example by editing ~/.logik_firestorm/read_only or calling the bridge directly)."
    ),
)

# --tools core (FIRESTORM_TOOLS=core): only these tools are offered. 121 tools are more
# than small or local models choose from reliably; these cover browsing, clip info and
# frames, the desktop, batch rendering, the timeline's structure, import and export.
CORE_TOOLS = {
    "flame_status", "get_flame_version", "get_current_project", "get_project_details",
    "get_libraries", "browse_library", "find_by_name", "get_clip_info", "get_clip_frame",
    "get_media_panel_selection", "get_current_desktop", "get_desktop_reel_groups",
    "get_reel_group_contents", "get_desktop_clip_info",
    "get_batch_groups", "open_batch_group", "get_batch_nodes", "get_batch_render_nodes",
    "render_batch_nodes", "set_batch_node_folder",
    "get_sequence_structure", "get_segment_info", "get_markers",
    "list_directory", "import_clip", "create_folder", "create_reel", "rename_clip",
    "list_export_presets", "export_clip", "show_console_message", "commit_project",
}
TOOL_SET = os.environ.get("FIRESTORM_TOOLS", "all").strip().lower()
if TOOL_SET == "core":
    _register_tool = mcp.tool

    def _core_only(*args, **kwargs):
        decorate = _register_tool(*args, **kwargs)
        return lambda fn: decorate(fn) if fn.__name__ in CORE_TOOLS else fn

    mcp.tool = _core_only

# Bridge URL cache (avoid scanning on every call)
_bridge_cache = {"url": None, "expires": 0}


def _find_bridge() -> str:
    """Scan localhost ports to find the running Firestorm bridge. Returns base URL."""
    now = time.time()
    if _bridge_cache["url"] and now < _bridge_cache["expires"]:
        # Verify cached URL is still alive
        try:
            r = httpx.get(f"{_bridge_cache['url']}/status", timeout=1)
            if r.status_code == 200 and r.json().get("bridge") == "firestorm_bridge":
                return _bridge_cache["url"]
        except Exception:
            pass
    # Full scan
    for port in BRIDGE_PORT_RANGE:
        try:
            r = httpx.get(f"http://127.0.0.1:{port}/status", timeout=0.5)
            if r.status_code == 200 and r.json().get("bridge") == "firestorm_bridge":
                url = f"http://127.0.0.1:{port}"
                _bridge_cache["url"] = url
                _bridge_cache["expires"] = now + 30
                return url
        except Exception:
            continue
    raise BridgeError(
        "Cannot find the Firestorm bridge on ports 9876-9890. "
        "In the Flame Python Console run:\n"
        "  import firestorm_bridge; firestorm_bridge.start()"
    )


def _token() -> str:
    """Return the bridge token, read fresh so a regenerated token is picked up."""
    token = os.environ.get("FIRESTORM_TOKEN", "").strip()
    if token:
        return token
    try:
        with open(TOKEN_PATH) as f:
            token = f.read().strip()
    except OSError:
        token = ""
    if not token:
        raise BridgeError(
            f"No Firestorm bridge token found at {TOKEN_PATH}. The bridge writes it "
            "when it starts, for the user running Flame; this server must run as "
            "the same user, or have FIRESTORM_TOKEN set."
        )
    return token


def _call(action: str, params: dict = None) -> dict:
    """POST an action to the Firestorm bridge inside Flame and return the result."""
    if params is None:
        params = {}
    bridge_url = _find_bridge()
    try:
        r = httpx.post(
            f"{bridge_url}/execute",
            json={"action": action, "params": params},
            headers={"Authorization": f"Bearer {_token()}"},
            timeout=TIMEOUT,
        )
        if r.status_code == 401:
            raise BridgeError(
                f"Firestorm bridge at {bridge_url} rejected the token. Check that "
                "FIRESTORM_TOKEN is not set to a stale value and that Flame is "
                "running as the same user as this server."
            )
        # The bridge reports a failed action as a 500 with the reason in the body
        try:
            data = r.json()
        except ValueError:
            data = None
        if not isinstance(data, dict):
            r.raise_for_status()
            raise BridgeError(f"Unexpected reply from Firestorm bridge at {bridge_url}.")
        if not data.get("ok"):
            message = f"Flame action '{action}' failed: {data.get('error') or 'Unknown bridge error'}"
            tb = (data.get("traceback") or "").strip()
            if tb:
                message += f"\n\n{tb}"
            raise BridgeError(message)
        return data["result"]
    except httpx.ConnectError:
        _bridge_cache["url"] = None
        raise BridgeError(f"Lost connection to Firestorm bridge at {bridge_url}.")
    except httpx.TimeoutException:
        raise BridgeError(f"Firestorm bridge at {bridge_url} did not answer '{action}' within {TIMEOUT:.0f} s.")


def _fetch_frame(node: str, frame: int = -1, width: int = 960) -> tuple[bytes, dict]:
    """GET /thumb from the bridge: one frame of a clip as PNG, and what was read."""
    bridge_url = _find_bridge()
    params = {"node": node, "w": str(width)}
    if frame >= 0:
        params["frame"] = str(frame)
    try:
        r = httpx.get(f"{bridge_url}/thumb", params=params,
                      headers={"Authorization": f"Bearer {_token()}"}, timeout=TIMEOUT)
    except httpx.ConnectError:
        _bridge_cache["url"] = None
        raise BridgeError(f"Lost connection to Firestorm bridge at {bridge_url}.")
    except httpx.TimeoutException:
        raise BridgeError(f"Firestorm bridge at {bridge_url} did not return the frame within {TIMEOUT:.0f} s.")
    if r.status_code == 404:
        raise BridgeError("This Flame is running a bridge without frame reading. "
                          "Update the bridge from the Logik Firestorm menu and restart Flame.")
    if r.status_code != 200:
        try:
            error = r.json().get("error")
        except ValueError:
            error = r.text[:300]
        raise BridgeError(f"Could not read the frame: {error}")
    try:
        info = json.loads(r.headers.get("X-Frame-Info") or "{}")
    except ValueError:
        info = {}
    return r.content, info


# ---------------------------------------------------------------------------
# Status / discovery (kept in main server.py)
# ---------------------------------------------------------------------------

@mcp.tool()
def flame_status() -> dict:
    """Check if the Firestorm bridge is reachable and return its status, including
    read_only: true while the user has the bridge set to refuse changes."""
    url = _find_bridge()
    r = httpx.get(f"{url}/status", timeout=5)
    data = r.json()
    data["url"] = url
    return data


@mcp.tool()
def get_flame_version() -> dict:
    """Return the running Flame version."""
    return _call("get_version")


# ---------------------------------------------------------------------------
# Import tool modules (each registers tools on the shared `mcp` instance)
# ---------------------------------------------------------------------------

from mcp_server.tools_project import *    # noqa: F401,F403,E402
from mcp_server.tools_library import *    # noqa: F401,F403,E402
from mcp_server.tools_batch import *      # noqa: F401,F403,E402
from mcp_server.tools_media import *      # noqa: F401,F403,E402
from mcp_server.tools_ui import *         # noqa: F401,F403,E402
from mcp_server.tools_clip import *       # noqa: F401,F403,E402
from mcp_server.tools_sequence import *   # noqa: F401,F403,E402
from mcp_server.tools_desktop import *    # noqa: F401,F403,E402
from mcp_server.tools_export import *     # noqa: F401,F403,E402
from mcp_server.tools_python import *     # noqa: F401,F403,E402
from mcp_server.tools_skills import *     # noqa: F401,F403,E402


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    mcp.run()
