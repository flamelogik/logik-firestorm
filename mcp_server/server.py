#!/usr/bin/env python3
"""
Logik Firestorm Server
Logik Firestorm: connects an AI assistant (via MCP) to a running Autodesk Flame
through the firestorm_bridge HTTP bridge on localhost (ports 9876-9890), or, with
FIRESTORM_BRIDGE and FIRESTORM_REMOTE_DIR set, on another machine over TLS.

Architecture:
  - _find_bridge() locates the bridge and checks that it answers; a busy Flame fails
    at once instead of holding the tool call for minutes
  - _call(action, params) posts to the bridge and returns the result
  - Tools are organized in separate modules, imported at the bottom
"""

import contextlib
import contextvars
import functools
import inspect
import os
import re
import socket
import ssl
import time
import httpx
import json
from typing import Annotated
from urllib.parse import urlsplit
from pydantic import Field
try:   # mcp 2.x
    from mcp.server.mcpserver import MCPServer, Image
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:   # mcp 1.x
    from mcp.server.fastmcp import FastMCP as MCPServer, Image
    from mcp.server.fastmcp.exceptions import ToolError


class BridgeError(ToolError):
    """A failure to report to the assistant as is. mcp 2.x hides the text of any other exception."""

BRIDGE_PORT_RANGE = range(9876, 9891)
# Longer than the bridge's own 120 s wait for Flame's main thread, so the bridge always
# answers first and an action this server gave up on can never run later
TIMEOUT = 130.0
# A bridge that takes the connection but doesn't answer /status within this is busy:
# while Flame's main thread is blocked no Python runs in Flame, not even /status
PROBE_TIMEOUT = 3.0
# How long a bridge that answered counts as ready without asking again
READY_CACHE = 2.0


def _config_dir() -> str:
    """The folder the bridge keeps its token and read_only switch in: $XDG_CONFIG_HOME/
    logik_firestorm, else ~/.config/logik_firestorm (a copy of firestorm_bridge._config_dir,
    which Flame loads on its own), or ~/.logik_firestorm while only that exists: a bridge
    from before the move that hasn't been restarted. Worked out on every call."""
    home = os.path.expanduser("~")
    base = os.environ.get("XDG_CONFIG_HOME", "")
    new = os.path.join(base if os.path.isabs(base) else os.path.join(home, ".config"), "logik_firestorm")
    old = os.path.join(home, ".logik_firestorm")
    return old if not os.path.isdir(new) and os.path.isdir(old) else new


def _token_path() -> str:
    """Written by the bridge on first start; FIRESTORM_TOKEN overrides it."""
    return os.path.join(_config_dir(), "token")


def _read_only_path() -> str:
    return os.path.join(_config_dir(), "read_only")


mcp = MCPServer(
    "Logik Firestorm",
    instructions=(
        "You are connected to a live Autodesk Flame instance via a local bridge (Logik Firestorm). "
        "You can manage projects, workspaces, libraries, folders, reels, clips, sequences, "
        "batch groups, batch nodes, media import/export, timeline editing (insert, overwrite, "
        "trim, slip, smart replace), segment effects, markers, clip operations (duplicate, "
        "copy, move, reformat, colour space, bit depth, render), desktop reel management, "
        "export with presets, console messages, and more. Use run_python for anything not "
        "covered by a specific tool; before writing that code, read flame_api_guide and look the "
        "calls up with search_api or introspect, which read the running Flame's own API docs. "
        "All Flame API calls run safely on Flame's main thread. "
        "The user can switch the bridge to read-only (flame_status shows read_only). While it "
        "is on, only reads work and anything that would change Flame, run_python and "
        "execute_command included, is refused. When that happens, say what you were about to "
        "do and ask the user to switch read-only off; never switch it off or work around it "
        "yourself (for example by editing ~/.config/logik_firestorm/read_only or calling the bridge directly)."
        " Agents can share Flame with acquire_flame and release_flame. While another agent (or the user, "
        "after hand_over) holds the lease, your changes are refused with who holds it and why: wait, or "
        "ask the user; never work around it. Pass your own agent name as `agent` on every "
        "Firestorm call (subagents too, each its own name): the lease tells callers apart only by it."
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

# Every tool takes an optional `agent`: the caller's name for the bridge's lease, sent as
# the X-Firestorm-Agent header with that call only. Claude Code doesn't tell an MCP server
# which subagent is calling, and subagents share one server process, so the name has to
# come with each call. It is held in a context variable for the length of the call, so
# overlapping calls (each runs in its own worker thread) never see each other's name.
AGENT_HEADER = "X-Firestorm-Agent"
AGENT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@:-]{0,63}$")   # as the bridge checks it
_call_agent = contextvars.ContextVar("firestorm_agent", default=None)
_AGENT_ARG = Annotated[str, Field(description="Your agent name, for the Flame lease; pass the same name on every call.")]


def _checked_agent(name: str, allow_user: bool = False):
    """name, stripped, or None if empty; BridgeError if it can't be an agent name."""
    name = (name or "").strip()
    if not name:
        return None
    if not AGENT_NAME.match(name):
        raise BridgeError(f"agent must be a name of letters, digits and . _ @ : - (up to 64), not {name!r}.")
    if name == "user" and not allow_user:
        raise BridgeError("'user' is the person at the dashboard, not an agent name; choose your own.")
    return name


@contextlib.contextmanager
def _as_agent(name):
    token = _call_agent.set(name)
    try:
        yield
    finally:
        _call_agent.reset(token)


def _agent_name():
    """The name sent with this call: its `agent` argument, else FIRESTORM_AGENT, else None."""
    return _call_agent.get() or os.environ.get("FIRESTORM_AGENT", "").strip() or None


def _with_agent(fn):
    """fn with an extra optional `agent` argument, unless it has its own (the lease tools)."""
    sig = inspect.signature(fn)
    if "agent" in sig.parameters:
        return fn

    @functools.wraps(fn)
    def tool(*args, agent: str = "", **kwargs):
        with _as_agent(_checked_agent(agent)):
            return fn(*args, **kwargs)

    extra = inspect.Parameter("agent", inspect.Parameter.KEYWORD_ONLY, default="", annotation=_AGENT_ARG)
    tool.__signature__ = sig.replace(parameters=[*sig.parameters.values(), extra])
    tool.__annotations__ = dict(getattr(fn, "__annotations__", {}), agent=_AGENT_ARG)
    return tool


_register_named_tool = mcp.tool


def _tool_with_agent(*args, **kwargs):
    decorate = _register_named_tool(*args, **kwargs)
    return lambda fn: decorate(_with_agent(fn))


mcp.tool = _tool_with_agent

# The last bridge found answering, trusted for READY_CACHE seconds
_bridge_cache = {"url": None, "expires": 0}
# Bridge URL -> (time, /status reply) of its last answer, for flame_status while it is silent
_last_ready = {}
# Bridge URL -> when it was first found taking connections without answering
_silent_since = {}


def _remote_dir():
    """FIRESTORM_REMOTE_DIR: the folder with remote_token and cert.pem copied from a
    Flame workstation, or None for the bridge on this machine."""
    folder = os.environ.get("FIRESTORM_REMOTE_DIR", "").strip()
    if not folder:
        return None
    folder = os.path.expanduser(folder)
    # A folder named under ~/.logik_firestorm, from before the move, whose link to the
    # new place has been deleted: look in the new place
    old = os.path.join(os.path.expanduser("~"), ".logik_firestorm")
    if folder.startswith(old + os.sep) and not os.path.isdir(folder):
        moved = os.path.join(_config_dir(), folder[len(old) + 1:])
        if os.path.isdir(moved):
            return moved
    return folder


def _verify():
    """httpx's `verify` for the bridge. A remote bridge must present exactly the
    certificate copied from it; nothing else is trusted for it."""
    folder = _remote_dir()
    if not folder:
        return True
    cert = os.path.join(folder, "cert.pem")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)   # verify_mode CERT_REQUIRED
    # Only this one certificate is trusted, so the name used to reach the bridge
    # needn't be one the certificate lists
    context.check_hostname = False
    try:
        context.load_verify_locations(cert)
    except (OSError, ssl.SSLError) as exc:
        raise BridgeError(f"Cannot load the bridge certificate {cert}: {exc}. Copy it from "
                          "the Flame workstation's ~/.config/logik_firestorm/tls/cert.pem.")
    return context


def _cert_refused(exc) -> bool:
    """True if a connection failed because the bridge's certificate isn't the pinned one."""
    while exc is not None:
        if isinstance(exc, ssl.SSLCertVerificationError):
            return True
        exc = exc.__cause__ or exc.__context__
    return False


def _probe(url: str):
    """("ready", /status reply), ("busy", None) or ("down", reason) for the bridge at url."""
    parts = urlsplit(url)
    started = time.time()
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
        socket.create_connection((parts.hostname, port), timeout=PROBE_TIMEOUT).close()
    except (OSError, ValueError) as exc:
        _silent_since.pop(url, None)
        return "down", str(exc)
    try:
        try:
            auth = {"Authorization": f"Bearer {_token()}"}   # the lease and busy_reason are for token holders
        except BridgeError:
            auth = {}                                         # unauthorized shows up on the first real call
        r = httpx.get(f"{url}/status", headers=auth, verify=_verify(), timeout=PROBE_TIMEOUT)
    except httpx.TimeoutException:
        # Connected, but no reply (for a remote bridge, often not even the TLS handshake):
        # Flame's main thread is holding up Python
        _silent_since.setdefault(url, started)
        return "busy", None
    except httpx.TransportError as exc:
        if _cert_refused(exc):
            raise BridgeError(
                f"Refused the bridge at {url}: its certificate is not the one in "
                f"{os.path.join(_remote_dir() or '', 'cert.pem')}. If the workstation made a "
                "new one, copy ~/.config/logik_firestorm/tls/cert.pem from it again.")
        _silent_since.pop(url, None)
        return "down", str(exc) or type(exc).__name__
    _silent_since.pop(url, None)
    try:
        data = r.json()
    except ValueError:
        data = None
    if r.status_code == 200 and isinstance(data, dict) and data.get("bridge") == "firestorm_bridge":
        _last_ready[url] = (time.time(), data)
        return "ready", data
    error = data.get("error") if isinstance(data, dict) else None
    return "down", f"not a Firestorm bridge (HTTP {r.status_code}{': ' + error if error else ''})"


def _check():
    """(state, url, info): "ready" with the /status reply, "busy" or "down" with a reason.
    FIRESTORM_BRIDGE names the bridge; otherwise the local ports are scanned."""
    url = os.environ.get("FIRESTORM_BRIDGE", "").strip().rstrip("/")
    if url:
        state, info = _probe(url)
        return state, url, info
    if _remote_dir():
        raise BridgeError("FIRESTORM_REMOTE_DIR is set but FIRESTORM_BRIDGE is not. Set "
                          "FIRESTORM_BRIDGE to the remote bridge's URL, e.g. https://flame01:9900.")
    urls = [f"http://127.0.0.1:{port}" for port in BRIDGE_PORT_RANGE]
    if _bridge_cache["url"] in urls:
        urls.remove(_bridge_cache["url"])
        urls.insert(0, _bridge_cache["url"])
    silent = None
    for u in urls:
        state, info = _probe(u)
        if state == "ready":
            return state, u, info
        if state == "busy" and silent is None:
            silent = u
    # A port that takes connections but doesn't answer is a busy bridge, not a missing one
    if silent:
        return "busy", silent, None
    return "down", None, None


def _not_ready(state: str, url, info) -> str:
    """What to tell the assistant about a bridge that is busy or down."""
    if state == "busy":
        silent = time.time() - _silent_since.get(url, time.time())
        return (f"Flame is busy: the bridge at {url} takes connections but has not answered for "
                f"{silent:.0f} s (a render, an open dialog, or Flame waiting for a key to be "
                "released). Nothing was sent; try again later (flame_status shows when it answers again).")
    if url:
        parts = urlsplit(url)
        return (f"Cannot reach the Firestorm bridge at {parts.hostname}:{parts.port} ({info}). "
                "Check that Flame is running there with remote access enabled in its "
                "firestorm_config.json, that this machine is in remote.allow_from, and that the "
                f"firewall lets the port in (Rocky Linux: firewall-cmd --add-port={parts.port}/tcp).")
    return ("Cannot find the Firestorm bridge on ports 9876-9890. "
            "In the Flame Python Console run:\n"
            "  import firestorm_bridge; firestorm_bridge.start()")


def _find_bridge() -> str:
    """URL of a bridge that answers now. If Flame is busy or the bridge is down this
    fails at once, before anything is sent."""
    now = time.time()
    if _bridge_cache["url"] and now < _bridge_cache["expires"]:
        return _bridge_cache["url"]
    state, url, info = _check()
    if state != "ready":
        raise BridgeError(_not_ready(state, url, info))
    _bridge_cache["url"] = url
    _bridge_cache["expires"] = now + READY_CACHE
    return url


def _token() -> str:
    """Return the bridge token, read fresh so a regenerated token is picked up."""
    token = os.environ.get("FIRESTORM_TOKEN", "").strip()
    if token:
        return token
    path = os.path.join(_remote_dir(), "remote_token") if _remote_dir() else _token_path()
    try:
        with open(path) as f:
            token = f.read().strip()
    except OSError:
        token = ""
    if not token and _remote_dir():
        raise BridgeError(
            f"No Firestorm remote token found at {path}. Copy ~/.config/logik_firestorm/remote_token "
            "from the Flame workstation (it is made when remote access first starts there).")
    if not token:
        raise BridgeError(
            f"No Firestorm bridge token found at {path}. The bridge writes it "
            "when it starts, for the user running Flame; this server must run as "
            "the same user, or have FIRESTORM_TOKEN set."
        )
    return token


def _call(action: str, params: dict = None) -> dict:
    """POST an action to the Firestorm bridge inside Flame and return the result."""
    if params is None:
        params = {}
    bridge_url = _find_bridge()
    headers = {"Authorization": f"Bearer {_token()}"}
    if _agent_name():
        headers[AGENT_HEADER] = _agent_name()
    try:
        r = httpx.post(
            f"{bridge_url}/execute",
            json={"action": action, "params": params},
            headers=headers,
            verify=_verify(),
            timeout=TIMEOUT,
        )
        if r.status_code == 401:
            raise BridgeError(_unauthorized(bridge_url))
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


def _unauthorized(url: str) -> str:
    if _remote_dir():
        return (f"Firestorm bridge at {url} rejected the token. Copy "
                "~/.config/logik_firestorm/remote_token from the Flame workstation again (it changes "
                "when someone deletes it there and restarts Flame), and check that "
                "FIRESTORM_TOKEN is not set to a stale value.")
    return (f"Firestorm bridge at {url} rejected the token. Check that "
            "FIRESTORM_TOKEN is not set to a stale value and that Flame is "
            "running as the same user as this server.")


def _fetch_frame(node: str, frame: int = -1, width: int = 960) -> tuple[bytes, dict]:
    """GET /thumb from the bridge: one frame of a clip as PNG, and what was read."""
    bridge_url = _find_bridge()
    params = {"node": node, "w": str(width)}
    if frame >= 0:
        params["frame"] = str(frame)
    try:
        r = httpx.get(f"{bridge_url}/thumb", params=params, headers={"Authorization": f"Bearer {_token()}"},
                      verify=_verify(), timeout=TIMEOUT)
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
    """Check the Firestorm bridge. `state` is "ready" (it answers; also read_only, and
    `running` and `queued`: the action Flame is running now and how many wait), "busy"
    (Flame takes connections but has not answered for `silent_seconds`: a render, a dialog,
    or Flame waiting for a key; tool calls fail at once, sending nothing, until it answers
    again), "down" (nothing to connect to) or "unauthorized" (it answers but refuses this
    server's token). read_only is true while the user has the bridge set to refuse changes.
    `lease` is who holds Flame (holder, class, purpose, seconds_left, a pending_boot and
    what it waits on, who else waits), or null when nobody does; `busy_reason` what the
    bridge is running (an action, a render); `agent` the name this server sends. While
    busy, `last_known` is what the bridge said when it last answered: a modal dialog can't
    be told from a render, since neither lets the bridge answer."""
    state, url, info = _check()
    if state == "busy":
        data = {"state": "busy", "url": url,
                "silent_seconds": round(time.time() - _silent_since.get(url, time.time()), 1),
                "message": _not_ready(state, url, info), "agent": _agent_name()}
        if url in _last_ready:
            seen, last = _last_ready[url]
            data["last_known"] = {"seconds_ago": round(time.time() - seen, 1), "running": last.get("running"),
                                  "busy_reason": last.get("busy_reason"), "lease": last.get("lease")}
        if not _remote_dir():
            # The bridge can't say while it's silent, but on this machine the file is the setting
            data["read_only"] = os.path.exists(_read_only_path())
        return data
    if state == "down":
        return {"state": "down", "url": url, "message": _not_ready(state, url, info)}
    data = dict(info, state="ready", url=url, agent=_agent_name())
    try:
        r = httpx.get(f"{url}/log", headers={"Authorization": f"Bearer {_token()}"},
                      verify=_verify(), timeout=PROBE_TIMEOUT)
        if r.status_code == 401:
            data.update(state="unauthorized", message=_unauthorized(url))
    except BridgeError as exc:   # no token to send
        data.update(state="unauthorized", message=str(exc))
    except httpx.TimeoutException:
        pass   # /status answered a moment ago; the next call will say if Flame got busy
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
from mcp_server.tools_lease import *      # noqa: F401,F403,E402


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    mcp.run()
