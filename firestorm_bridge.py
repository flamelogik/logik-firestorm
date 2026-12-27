################################################################################
#
# firestorm_bridge.py
#
# HTTP bridge that exposes the Flame Python API to external processes over
# localhost. Started by firestorm_hook.py via app_initialized().
#
# Listens on 127.0.0.1:9876+ (auto-selects first free port)
# All endpoints expect/return JSON.
#
# Threading model:
#   - HTTP server runs in a background thread (handles network I/O only)
#   - All Flame API calls dispatch to Flame's main thread via _work_queue
#   - flame.schedule_idle_event(_idle_drain) drains the queue on main thread
#   - Results returned via per-request threading.Event + result dict
#
# Architecture:
#   - Actions registered via @_action("name") decorator
#   - _ACTIONS dict maps action name -> handler function
#   - Action log (last 200 entries) at GET /log; POST /execute with "log": false stays out of it
#   - Action catalog at GET /actions
#   - Web dashboard at GET /, tools reference at GET /docs, both from web/
#
# Security:
#   - /execute, /log and /actions require "Authorization: Bearer <token>"
#   - The token is generated once per user and kept in ~/.config/logik_firestorm/token
#     (CONFIG_DIR; mode 600); the MCP server reads the same file
#   - Requests whose Host header is not this bridge's own localhost address
#     are refused (blocks DNS rebinding)
#   - Remote access (off unless "remote" in firestorm_config.json enables it) is a
#     second listener: TLS only, for the addresses in remote.allow_from, with its
#     own token in CONFIG_DIR/remote_token and a self-signed certificate in
#     CONFIG_DIR/tls/. It answers to the machine's own names and addresses
#   - No CORS headers are sent, so other web pages cannot call the bridge
#   - The dashboard gets the token from the URL fragment; open it with
#     Logik Firestorm > Open Dashboard, or firestorm_bridge.dashboard_url()
#
################################################################################

import errno
import hashlib
import hmac
import ipaddress
import os
import secrets
import socket
import threading
import json
import re
import struct
import subprocess
import sys
import zlib
from urllib.parse import urlsplit, parse_qs
import time
import traceback
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BRIDGE_PORT_DEFAULT = 9876
BRIDGE_PORT = BRIDGE_PORT_DEFAULT
_server_started = False
_server = None

# Work queue for main-thread dispatch. Each item is a dict whose "state" goes from
# queued to running to done, or from queued to abandoned (its waiter gave up) or expired
# (its deadline passed before Flame let the drain run). _work_lock guards the queue and
# every state change, so an item is either run or given up on, never both.
_work_queue = deque()
_work_lock = threading.Lock()
_running = None          # {"action", "started"} while the drain runs an action
_DISPATCH_TIMEOUT = 120  # keep below the MCP server's HTTP timeout, so the bridge answers first

# Action log (circular buffer)
_action_log = deque(maxlen=200)


class _Logs:
    """For a mutating call: appends to its action log (or the throwaway list of a call
    that stays out of it) and to the audit log."""
    def __init__(self, log):
        self.log = log

    def append(self, entry):
        self.log.append(entry)
        _audit_log.append(entry)


class _LeaseRefused(Exception):
    """A call the lease refuses (queued, or an acquire that is not granted); its message is the whole story."""

# Identifies the code Flame actually loaded, so a client can tell when the file on
# disk has moved on and Flame needs a restart
with open(os.path.abspath(__file__), "rb") as _f:
    BUILD_ID = hashlib.sha256(_f.read()).hexdigest()[:12]


def _config_dir() -> str:
    """This user's Logik Firestorm folder: $XDG_CONFIG_HOME/logik_firestorm, else
    ~/.config/logik_firestorm. mcp_server/server.py has a copy of this rule, because Flame
    loads this file on its own."""
    base = os.environ.get("XDG_CONFIG_HOME", "")
    if not os.path.isabs(base):
        base = os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "logik_firestorm")


CONFIG_DIR = _config_dir()


def _cache_dir() -> str:
    """Where the frame cache goes: ~/Library/Caches/logik_firestorm on macOS, else
    $XDG_CACHE_HOME/logik_firestorm, else ~/.cache/logik_firestorm."""
    home = os.path.expanduser("~")
    if sys.platform == "darwin":
        return os.path.join(home, "Library", "Caches", "logik_firestorm")
    base = os.environ.get("XDG_CACHE_HOME", "")
    if not os.path.isabs(base):
        base = os.path.join(home, ".cache")
    return os.path.join(base, "logik_firestorm")

# Where versions before the move kept it. prepare_config_dir moves it from there.
OLD_CONFIG_DIR = os.path.join(os.path.expanduser("~"), ".logik_firestorm")

# Auth token shared with the MCP server
TOKEN_PATH = os.path.join(CONFIG_DIR, "token")
_token = None

# Remote access: a second listener, TLS only, for other machines, switched on by "remote"
# in firestorm_config.json. It has its own token, so a copy of it never opens the local
# listener and the local token never works from the network.
REMOTE_TOKEN_PATH = os.path.join(CONFIG_DIR, "remote_token")
TLS_DIR = os.path.join(CONFIG_DIR, "tls")
REMOTE_PORT_DEFAULT = 9900
_REMOTE_TIMEOUT = 10     # seconds for a remote client's TLS handshake and each read
_remote_server = None
_remote_token = None
_remote_hosts = frozenset()   # Host header values the remote listener answers to
_remote_read_only_off = False
_remote_lock = threading.Lock()   # one remote start or stop at a time

# Read-only switch. The file is the setting: it exists while read-only is on, so it
# survives a Flame restart and the menu bar app can flip it while Flame is busy.
READ_ONLY_PATH = os.path.join(CONFIG_DIR, "read_only")

# Actions allowed while read-only is on. Anything not listed counts as a change, so a
# new action is blocked until someone decides it is safe to add here.
_READ_ACTIONS = frozenset({
    "introspect", "introspect_library", "get_version", "get_current_user",
    "get_projects", "get_current_project", "get_project_details", "get_context_variables",
    "get_current_workspace", "get_current_desktop", "get_desktop_reel_groups",
    "get_reel_group_contents", "get_desktop_clip_info",
    "get_libraries", "browse_library", "get_library_contents", "get_folders",
    "get_folder_contents", "get_clips_in_folder", "get_reels", "get_clips_in_reel",
    "get_clip_info", "get_clip_file_path", "is_clip_rendered", "get_sequences", "find_by_name",
    "get_sequence_structure", "get_segment_info", "get_segment_effects",
    "get_segment_effect_types", "get_markers", "get_timeline_info", "get_current_segment",
    "get_batch_groups", "get_batch_nodes", "get_batch_node_types", "get_batch_node_info",
    "get_batch_reels", "get_batch_shelf_reels", "get_batch_iterations",
    "list_export_presets", "get_batch_render_nodes", "get_mediahub_files_path", "get_mediahub_archives_path",
    "get_current_tab", "get_media_panel_selection", "list_directory", "get_skills",
    "search_api", "get_render_job", "get_graph", "get_node_params",
    # Change only the bridge's own lease state, never Flame (a context restore checks
    # read-only itself)
    "acquire_flame", "release_flame", "hand_over", "get_audit_log",
    # Touch nothing in the project: a Finder window and a line in Flame's message bar
    "reveal_in_finder", "show_console_message",
})


def read_only() -> bool:
    return os.path.exists(READ_ONLY_PATH)


def set_read_only(enabled: bool):
    if enabled:
        os.makedirs(os.path.dirname(READ_ONLY_PATH), mode=0o700, exist_ok=True)
        # Set the mode here: Flame runs with umask 0, so open() alone makes it world-writable
        fd = os.open(READ_ONLY_PATH, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write("Firestorm bridge is read-only while this file exists.\n")
        os.chmod(READ_ONLY_PATH, 0o600)
    elif os.path.exists(READ_ONLY_PATH):
        os.remove(READ_ONLY_PATH)


def _make_folders(path):
    """Create path and any missing parents with mode 700, whatever the umask (Flame's is 0).
    Folders that already exist keep their mode."""
    missing = []
    while not os.path.isdir(path):
        missing.append(path)
        path = os.path.dirname(path)
    for folder in reversed(missing):
        try:
            os.mkdir(folder, 0o700)
        except FileExistsError:
            continue   # made by another process meanwhile
        os.chmod(folder, 0o700)


def prepare_config_dir(old=None, new=None):
    """Make sure this user's folder (CONFIG_DIR) exists, moving it from OLD_CONFIG_DIR first
    if an older version left it there. Only the process that moves it leaves a link at the
    old place, so paths naming it (FIRESTORM_REMOTE_DIR, older registrations) keep working;
    a link the user deleted is never made again. When both folders exist nothing is merged:
    the new one is used. Run by the bridge, the CLI and the install scripts, maybe at once:
    a rename either happens, or finds the old folder gone or the new one there. Returns a
    line to show the user, or None."""
    old = old or OLD_CONFIG_DIR
    new = new or CONFIG_DIR
    note = None
    if os.path.isdir(old) and os.path.realpath(old) != os.path.realpath(new):
        if os.path.lexists(new):
            note = f"Both {old} and {new} exist: using {new}, {old} is left as it is."
        else:
            _make_folders(os.path.dirname(new))
            if _move_folder(old, new):
                try:
                    os.symlink(new, old)
                except FileExistsError:
                    pass
                note = f"Moved {old} to {new}, with a link left at the old place."
    _make_folders(new)
    return note


def _move_folder(old, new) -> bool:
    """Move old to new: a rename on one filesystem, else a copy published with a rename and
    then the old folder removed. False if another process moved it first."""
    try:
        os.rename(old, new)
        return True
    except FileNotFoundError:
        return False   # moved by another process
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            if os.path.lexists(new):
                return False   # another process got there first
            raise
    import shutil
    tmp = f"{new}.moving-{os.getpid()}"
    shutil.copytree(old, tmp, symlinks=True)
    try:
        os.rename(tmp, new)
    except OSError:
        shutil.rmtree(tmp, ignore_errors=True)
        if os.path.lexists(new):
            return False   # another process's copy was published first
        raise
    shutil.rmtree(old, ignore_errors=True)
    return True


# ---------------------------------------------------------------------------
# PyAttribute helper
# ---------------------------------------------------------------------------

def _s(obj) -> str:
    """Strip surrounding single quotes from Flame PyAttribute objects."""
    s = str(obj)
    if len(s) >= 2 and s[0] == "'" and s[-1] == "'":
        s = s[1:-1]
    return s


def _safe(obj, attr, default=""):
    """Safely read an attribute, returning default if missing."""
    if hasattr(obj, attr):
        return _s(getattr(obj, attr))
    return default


class _FlameEncoder(json.JSONEncoder):
    def default(self, obj):
        return _s(obj)


# ---------------------------------------------------------------------------
# Port helper
# ---------------------------------------------------------------------------

def _find_free_port(start: int = BRIDGE_PORT_DEFAULT, end: int = 9890) -> int:
    import socket
    for port in range(start, end + 1):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise RuntimeError(f"No free port found in range {start}-{end}")


# ---------------------------------------------------------------------------
# Auth token
# ---------------------------------------------------------------------------

def _load_or_create_secret(path: str):
    """(token, created): the token in `path`, made (mode 600) if there is none yet."""
    try:
        with open(path) as f:
            token = f.read().strip()
        if token:
            # Tighten the file in case it was created or copied with looser modes
            os.chmod(path, 0o600)
            return token, False
    except FileNotFoundError:
        pass
    token = secrets.token_urlsafe(32)
    token_dir = os.path.dirname(path)
    os.makedirs(token_dir, mode=0o700, exist_ok=True)
    os.chmod(token_dir, 0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(token + "\n")
    os.chmod(path, 0o600)
    return token, True


def _load_or_create_token() -> str:
    """Return this user's bridge token, creating the token file on first use."""
    token, created = _load_or_create_secret(TOKEN_PATH)
    # A first start for this user: Read-only begins on unless the site config says otherwise
    if created and _site_config().get("read_only_default", True):
        set_read_only(True)
    return token


def _site_config() -> dict:
    """firestorm_config.json beside this file, written by the site; {} if there is none."""
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "firestorm_config.json")) as f:
            cfg = json.load(f)
        return cfg if isinstance(cfg, dict) else {}
    except (OSError, ValueError):
        return {}


def dashboard_url() -> str:
    """Dashboard URL carrying the token in its fragment (never sent to a server)."""
    return f"http://127.0.0.1:{BRIDGE_PORT}/#token={_token}"


# ---------------------------------------------------------------------------
# Flame object accessors (2026 hierarchy)
# ---------------------------------------------------------------------------

def _project():
    import flame
    return flame.projects.current_project

def _workspace():
    return _project().current_workspace

def _desktop():
    return _workspace().desktop

def _find_library(name):
    for lib in _workspace().libraries:
        if _s(lib.name) == name:
            return lib
    raise ValueError(f"Library not found: {name}")


# ---------------------------------------------------------------------------
# Action registry
# ---------------------------------------------------------------------------

_ACTIONS = {}

def _action(name, doc=""):
    """Decorator to register a bridge action handler."""
    def decorator(fn):
        fn._action_doc = doc or fn.__doc__ or ""
        _ACTIONS[name] = fn
        return fn
    return decorator


# ---------------------------------------------------------------------------
# Main-thread work queue drain
# ---------------------------------------------------------------------------

def _idle_drain():
    """Process pending work items on Flame's main thread, then reschedule."""
    global _running
    import flame
    while True:
        with _work_lock:
            if not _work_queue:
                break
            item = _work_queue.popleft()
            # The waiter may have given up, or its time may have run out while Flame was
            # too busy to let it say so. Either way the caller was told it failed: never
            # run it now.
            if item["state"] == "abandoned" or time.time() > item["deadline"]:
                item["state"] = "expired"
            else:
                item["state"] = "running"
                _running = {"action": item["action"], "started": time.time(), "agent": item.get("agent")}
        # A caller that polls (the menu bar app) asks to stay out of the action log
        log = _action_log if item["log"] else []
        entry = {"time": time.strftime("%H:%M:%S"), "action": item["action"]}
        if item["client"]:
            entry["client"] = item["client"]
        if item.get("agent"):
            entry["agent"] = item["agent"]
        mutating = item.get("mutating", False)
        if mutating:
            # The audit log keeps every mutating call, polled or not
            entry["args"] = _log_args(item["action"], item["params"])
            log = _Logs(log)
        if item["state"] == "expired":
            log.append(dict(entry, status="error", error="expired, not run", ms=0))
            item["event"].set()
            continue
        t0 = time.time()
        try:
            # The lease may have gone to someone else since this call was let in
            refusal = _lease_allows_queued(item.get("agent")) if mutating else None
            if refusal:
                raise _LeaseRefused(refusal)
            item["value"] = item["fn"](item["params"]) if "fn" in item else _dispatch(item["action"], item["params"])
            log.append(dict(entry, status="ok", ms=int((time.time() - t0) * 1000)))
            if mutating and item.get("agent"):
                _note_context(item["agent"])
        except Exception as exc:
            item["error"] = str(exc)
            # Failed run_python code: the message says where already, and the bridge's own
            # frames would only bury it
            code_error = isinstance(exc, _CodeError)
            item["traceback"] = "" if code_error or isinstance(exc, _LeaseRefused) else traceback.format_exc()
            log.append(dict(entry, status="error",
                            error=str(exc).splitlines()[0] if code_error else str(exc),
                            ms=int((time.time() - t0) * 1000)))
        finally:
            with _work_lock:
                item["state"] = "done"
                _running = None
            item["event"].set()
    if _server_started:
        flame.schedule_idle_event(_idle_drain)


def _main_thread_status() -> dict:
    """What Flame's main thread is doing for the bridge, for /status. Only answers when
    Python can run, so a Flame blocked outside Python still shows nothing at all."""
    with _work_lock:
        now = time.time()
        running = _running and {"action": _running["action"],
                                "seconds": round(now - _running["started"], 1)}
        queued = sum(1 for i in _work_queue if i["state"] == "queued" and now <= i["deadline"])
    return {"running": running, "queued": queued}


def _dispatch(action: str, params: dict):
    handler = _ACTIONS.get(action)
    if handler is None:
        raise ValueError(f"Unknown action: '{action}'")
    return handler(params)


# ===========================================================================
# ACTIONS — Introspection
# ===========================================================================

# The API reference is read from the running flame module, so it always matches the
# Flame build: nothing from Autodesk's docs is stored in this repository. Methods are
# Boost.Python functions, whose signature is only in the docstring ("name( (Type)arg1,
# ...) -> type :"); inspect.signature can't read it.
_SIG_LINE = re.compile(r"^\s*(\w+)\((.*)\)\s*->\s*(.*?)\s*:?\s*$")


def _api_doc(obj) -> str:
    d = getattr(obj, "__doc__", None)
    return d if isinstance(d, str) else ""   # some __doc__ values are property objects


def _api_split_doc(doc: str):
    """A docstring as (signatures, text): the Python signature lines, and the rest with
    Boost.Python's "C++ signature :" blocks dropped."""
    sigs, text, skip = [], [], False
    for line in doc.splitlines():
        stripped = line.strip()
        if stripped.startswith("C++ signature"):
            skip = True
            continue
        if skip:
            if not stripped:
                skip = False
            continue   # the C++ signature itself, up to the next blank line
        if _SIG_LINE.match(line):
            sigs.append(stripped.rstrip(" :"))
            continue
        text.append(line)
    import textwrap
    return sigs, textwrap.dedent("\n".join(text)).strip()


def _api_kind(member) -> str:
    import inspect
    if isinstance(member, property) or type(member).__name__ == "getset_descriptor":
        return "property"
    if inspect.isclass(member):
        return "class"
    if callable(member):
        return "method"
    return "value"


def _api_entry(name, member, full=False) -> dict:
    sigs, text = _api_split_doc(_api_doc(member))
    entry = {"name": name, "kind": _api_kind(member)}
    if sigs:
        entry["signature"] = sigs[0] if len(sigs) == 1 else sigs
    if full:
        entry["doc"] = text
    elif text:
        entry["summary"] = text.splitlines()[0][:160]
    return entry


def _api_members(obj) -> list:
    """The documented members of a module or class, or of an object's class (read from the
    class, so no property of the object is evaluated)."""
    import inspect
    owner = obj if inspect.ismodule(obj) or inspect.isclass(obj) else type(obj)
    out = []
    for name in sorted(dir(owner)):
        if name.startswith("__"):
            continue
        try:
            member = getattr(owner, name)
        except Exception:
            continue
        entry = _api_entry(name, member)
        if inspect.ismodule(owner) and entry["kind"] == "value":
            entry["type"] = type(member).__name__   # flame.batch, flame.projects, ...
        out.append(entry)
    if owner is not obj:
        # Attributes such as a clip's name live on each object, not on its class, and
        # have no docs. Listed by name only: reading them could be slow.
        common = set(dir(owner))
        out += [{"name": n, "kind": "attribute"} for n in sorted(dir(obj))
                if not n.startswith("__") and n not in common]
    return out


@_action("introspect", "Inspect any Flame API object by dot-path, with signatures and docstrings")
def _act_introspect(p):
    import flame, inspect
    path = p.get("path", "flame")
    obj, parent = flame, None
    for part in path.split(".")[1:]:
        parent, obj = obj, getattr(obj, part, None)
        if obj is None:
            return {"path": path, "value": None, "attrs": []}
    # The docs of a property live on the class: flame.batch.name gives the value
    member = obj
    if parent is not None and not (inspect.ismodule(parent) or inspect.isclass(parent)):
        member = getattr(type(parent), path.rsplit(".", 1)[-1], obj)
    entry = _api_entry(path.rsplit(".", 1)[-1], member, full=True)
    if entry["kind"] == "value":   # an object: its class, and that class's doc
        entry["type"] = type(obj).__name__
        entry["doc"] = entry.get("doc") or _api_split_doc(_api_doc(type(obj)))[1]
    result = {"path": path, "value": _s(obj), **entry,
              "attrs": [a for a in dir(obj) if not a.startswith("__")]}
    if inspect.ismodule(obj) or inspect.isclass(obj) or entry["kind"] == "value":
        result["members"] = _api_members(obj)
    return result


_api_index_cache = {}


def _api_index() -> list:
    """Every class, function and object in the flame module, and every member of each
    class, built once per Flame process."""
    import flame, inspect
    version = str(getattr(flame, "get_version", lambda: "")())
    if version in _api_index_cache:
        return _api_index_cache[version]
    index = []
    for name in sorted(dir(flame)):
        if name.startswith("_"):
            continue
        member = getattr(flame, name, None)
        sigs, text = _api_split_doc(_api_doc(member))
        index.append({"path": f"flame.{name}", "kind": _api_kind(member), "sigs": sigs, "doc": text})
        if inspect.isclass(member):
            for m in _api_members(member):
                full = getattr(member, m["name"], None)
                s, t = _api_split_doc(_api_doc(full))
                index.append({"path": f"flame.{name}.{m['name']}", "kind": m["kind"],
                              "sigs": s, "doc": t})
    _api_index_cache.clear()
    _api_index_cache[version] = index
    return index


@_action("search_api", "Search the Flame Python API's names, signatures and docstrings")
def _act_search_api(p):
    words = str(p.get("query", "")).lower().split()
    if not words:
        raise ValueError("Give a query: one or more words to find in names and docstrings.")
    limit = max(1, min(int(p.get("limit", 30)), 200))
    hits = []
    for e in _api_index():
        name = e["path"].lower()
        text = " ".join([name, *e["sigs"], e["doc"]]).lower()
        if all(w in text for w in words):
            # Names first: the last part being a word, every word in the path, then the
            # last part containing a word
            last = name.rsplit(".", 1)[-1]
            rank = (0 if last in words else 1,
                    0 if all(w in name for w in words) else 1,
                    0 if any(w in last for w in words) else 1, name)
            hits.append((rank, e))
    hits.sort(key=lambda h: h[0])
    out = []
    for _, e in hits[:limit]:
        r = {"path": e["path"], "kind": e["kind"]}
        if e["sigs"]:
            r["signature"] = e["sigs"][0]
        if e["doc"]:
            r["summary"] = e["doc"].splitlines()[0][:160]
        out.append(r)
    return {"query": p.get("query"), "count": len(hits), "results": out}

@_action("introspect_library", "Inspect a library object's attributes")
def _act_introspect_library(p):
    lib = _find_library(p["library"])
    attrs = [a for a in dir(lib) if not a.startswith("__")]
    return {"attrs": attrs}

_RUN_OUTPUT_LIMIT = 64 * 1024   # characters of print output returned; the rest is cut


class _RunTimeout(BaseException):
    """Not an Exception, so the code's own "except Exception" can't swallow it."""


class _CodeError(Exception):
    """run_python code that failed or ran out of time."""


@_action("run_python", "Execute arbitrary Python code in Flame context (returns result as string)")
def _act_run_python(p):
    import contextlib, io, flame
    code = p["code"]
    timeout = p.get("timeout")
    local_ns = {"flame": flame, "_s": _s, "_desktop": _desktop, "_workspace": _workspace}
    out = io.StringIO()
    previous_trace = sys.gettrace()
    if timeout is not None:
        # Above the request's own limit the caller would give up first and the code
        # would carry on unseen, so the limit stays below it
        timeout = float(timeout)
        if not 0 < timeout <= _DISPATCH_TIMEOUT - 5:
            raise ValueError(f"timeout must be between 0 and {_DISPATCH_TIMEOUT - 5} seconds.")
        deadline = time.monotonic() + timeout
        fired = []

        # Checked on each line of the code itself (frames compiled from "<string>"), so
        # it stops loops in the code, never fires inside the bridge or the standard
        # library, and cannot stop one long call into Flame
        def tracer(frame, event, arg):
            if frame.f_code.co_filename != "<string>":
                return None
            if time.monotonic() > deadline:
                fired.append(True)
                raise _RunTimeout()
            return tracer
        sys.settrace(tracer)
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            exec(code, local_ns)
    except _RunTimeout:
        raise _CodeError(_run_failure(f"Stopped after the {timeout:g} s timeout.", out))
    except (Exception, SystemExit) as exc:
        # SystemExit too: let through, it would end the drain and stop every action
        raise _CodeError(_run_failure(f"{type(exc).__name__}: {exc}", out,
                                        traceback.format_exc())) from None
    finally:
        sys.settrace(previous_trace)
    if timeout is not None and fired:
        # Python drops a trace function once it raises, so code that caught the stop
        # (a bare "except:") ran on to its end
        raise _CodeError(_run_failure(
            f"The {timeout:g} s timeout fired, but the code caught it (a bare 'except:') "
            "and ran on to its end, so it was not stopped.", out))
    result = {"ok": True, "result": str(local_ns.get("result", "OK"))}
    printed = out.getvalue()
    if printed:
        result["stdout"] = _cut_output(printed)
    return result


def _cut_output(text: str) -> str:
    if len(text) <= _RUN_OUTPUT_LIMIT:
        return text
    return text[:_RUN_OUTPUT_LIMIT] + f"\n[... {len(text) - _RUN_OUTPUT_LIMIT} more characters cut]"


def _run_failure(message: str, out, tb: str = "") -> str:
    """The error text for code that failed: what went wrong, where in the code (the
    frames inside it, not the bridge's), and what it printed before."""
    lines = [message]
    if tb:
        frames = tb.split('  File "<string>"', 1)
        if len(frames) == 2:
            # The frames only: the traceback's last line repeats the message
            where = ('  File "<string>"' + frames[1]).rstrip().splitlines()[:-1]
            lines.append("Where:\n" + "\n".join(where))
    printed = out.getvalue()
    if printed:
        lines.append("Printed before the error:\n" + _cut_output(printed).rstrip())
    return "\n".join(lines)


# ===========================================================================
# ACTIONS — Version
# ===========================================================================

@_action("get_version", "Get Flame version string")
def _act_get_version(p):
    import flame
    return {"version": flame.get_version()}


# ===========================================================================
# ACTIONS — Project
# ===========================================================================

@_action("get_projects", "List projects (usually just the current one)")
def _act_get_projects(p):
    proj = _project()
    return [{"name": _s(proj.name), "nickname": _s(proj.nickname)}]

@_action("get_current_project", "Get current project name and nickname")
def _act_get_current_project(p):
    proj = _project()
    return {"name": _s(proj.name), "nickname": _s(proj.nickname)}

@_action("get_project_details", "Get full project metadata")
def _act_get_project_details(p):
    proj = _project()
    return {
        "name": _safe(proj, "name"),
        "nickname": _safe(proj, "nickname"),
        "description": _safe(proj, "description"),
        "project_name": _safe(proj, "project_name"),
        "project_folder": _safe(proj, "project_folder"),
        "media_folder": _safe(proj, "media_folder"),
        "setups_folder": _safe(proj, "setups_folder"),
        "workspaces_count": int(_safe(proj, "workspaces_count", "1")),
    }

@_action("commit_project", "Save/commit the current project")
def _act_commit_project(p):
    _project().commit()
    return {"status": "committed"}

@_action("get_context_variables", "Get project context variables")
def _act_get_context_variables(p):
    return {"variables": _project().get_context_variables()}

@_action("set_context_variable", "Set a project context variable")
def _act_set_context_variable(p):
    _project().set_context_variable(p["key"], p["value"])
    return {"key": p["key"], "value": p["value"]}


# ===========================================================================
# ACTIONS — Workspace / Desktop
# ===========================================================================

@_action("get_current_workspace", "Get current workspace info")
def _act_get_current_workspace(p):
    ws = _workspace()
    return {"name": _safe(ws, "name", "workspace")}

@_action("get_current_desktop", "Get current desktop info")
def _act_get_current_desktop(p):
    d = _desktop()
    return {"name": _safe(d, "name", "desktop")}

@_action("create_library", "Create a new library in the workspace")
def _act_create_library(p):
    lib = _workspace().create_library(p["name"])
    return {"name": _s(lib.name)}

@_action("get_desktop_reel_groups", "List reel groups on the desktop")
def _act_get_desktop_reel_groups(p):
    return [{"name": _s(rg.name)} for rg in _desktop().reel_groups]

@_action("create_reel_group", "Create a reel group on the desktop or inside a library (pass library_name to target a library)")
def _act_create_reel_group(p):
    if p.get("library_name"):
        parent = _find_library(p["library_name"])
    else:
        parent = _desktop()
    rg = parent.create_reel_group(p["name"])
    return {"name": _s(rg.name)}

@_action("save_desktop", "Save the current desktop state")
def _act_save_desktop(p):
    _desktop().save()
    return {"status": "saved"}

@_action("clear_desktop", "Clear all items from the desktop")
def _act_clear_desktop(p):
    _desktop().clear()
    return {"status": "cleared"}


# ===========================================================================
# ACTIONS — Libraries
# ===========================================================================

@_action("get_libraries", "List all libraries in the workspace")
def _act_get_libraries(p):
    return [{"name": _s(lib.name)} for lib in _workspace().libraries]

@_action("rename_library", "Rename a library")
def _act_rename_library(p):
    lib = _find_library(p["name"])
    lib.name = p["new_name"]
    return {"name": _s(lib.name)}

_CONTAINER_ATTRS = ("folders", "reel_groups", "reels")

def _children(obj, attr):
    """Named children of a Flame container. Flame returns None for attributes an object lacks."""
    return list(getattr(obj, attr, None) or [])

def _resolve_container(lib, path):
    """Walk a slash-separated path of folders, reel groups and reels down from a library."""
    node = lib
    for part in [p for p in (path or "").split("/") if p]:
        for attr in _CONTAINER_ATTRS:
            match = next((c for c in _children(node, attr) if _s(c.name) == part), None)
            if match is not None:
                node = match
                break
        else:
            raise ValueError(f"Not found: {part} (in path {path})")
    return node

@_action("browse_library", "List what is inside a library, or a folder, reel group or reel within it")
def _act_browse_library(p):
    lib = _find_library(p["library"])
    node = _resolve_container(lib, p.get("path", ""))
    result = {"library": p["library"], "path": p.get("path", ""), "type": type(node).__name__}
    for attr in _CONTAINER_ATTRS + ("sequences", "clips", "batch_groups"):
        result[attr] = [{"name": _s(c.name)} for c in _children(node, attr)]
    # Clips and sequences carry their Wiretap node, for thumbnails (GET /thumb)
    for attr in ("sequences", "clips"):
        for entry, c in zip(result[attr], _children(node, attr)):
            entry["node"] = _wiretap_node(c)
    return result

@_action("get_library_contents", "Get all contents of a library")
def _act_get_library_contents(p):
    lib = _find_library(p["library"])
    result = {
        "folders": [{"name": _s(f.name)} for f in lib.folders] if hasattr(lib, "folders") else [],
        "reel_groups": [{"name": _s(rg.name)} for rg in _children(lib, "reel_groups")],
        "reels": [{"name": _s(r.name)} for r in lib.reels] if hasattr(lib, "reels") else [],
        "sequences": [{"name": _s(s.name)} for s in lib.sequences] if hasattr(lib, "sequences") else [],
    }
    if hasattr(lib, "batch_groups"):
        result["batch_groups"] = [{"name": _s(bg.name)} for bg in lib.batch_groups]
    return result

@_action("commit_library", "Commit/save a library")
def _act_commit_library(p):
    lib = _find_library(p["library"])
    lib.commit()
    return {"status": "committed"}


# ===========================================================================
# ACTIONS — Folders
# ===========================================================================

def _find_folder(lib, folder_path):
    """Find a folder by slash-separated path, searching recursively."""
    parts = [p for p in folder_path.split("/") if p]
    folders = lib.folders if hasattr(lib, "folders") else []
    target = None
    for part in parts:
        found = False
        for f in folders:
            if _s(f.name) == part:
                target = f
                folders = f.folders if hasattr(f, "folders") else []
                found = True
                break
        if not found:
            raise ValueError(f"Folder not found: {part} (in path {folder_path})")
    if target is None:
        raise ValueError(f"Folder path is empty")
    return target

@_action("create_folder", "Create a folder inside a library or parent folder")
def _act_create_folder(p):
    lib = _find_library(p["library"])
    parent_path = p.get("parent")
    if parent_path:
        parent = _find_folder(lib, parent_path)
    else:
        parent = lib
    folder = parent.create_folder(p["name"])
    return {"name": _s(folder.name)}

@_action("get_folders", "List folders in a library")
def _act_get_folders(p):
    lib = _find_library(p["library"])
    return [{"name": _s(f.name)} for f in lib.folders]

@_action("get_clips_in_folder", "List clips inside a folder")
def _act_get_clips_in_folder(p):
    lib = _find_library(p["library"])
    folder = _find_folder(lib, p["folder"])
    if hasattr(folder, "clips"):
        return [{"name": _s(c.name)} for c in folder.clips]
    return []

@_action("get_folder_contents", "List sub-folders, reels, and clips inside a folder")
def _act_get_folder_contents(p):
    lib = _find_library(p["library"])
    folder = _find_folder(lib, p["folder"])
    result = {"folders": [], "reel_groups": [{"name": _s(rg.name)} for rg in _children(folder, "reel_groups")],
              "reels": [], "clips": []}
    if hasattr(folder, "folders"):
        result["folders"] = [{"name": _s(f.name)} for f in folder.folders]
    if hasattr(folder, "reels"):
        result["reels"] = [{"name": _s(r.name)} for r in folder.reels]
    if hasattr(folder, "clips"):
        result["clips"] = [{"name": _s(c.name)} for c in folder.clips]
    return result


# ===========================================================================
# ACTIONS — Reels
# ===========================================================================

@_action("create_reel", "Create a reel inside a library")
def _act_create_reel(p):
    lib = _find_library(p["library"])
    reel = lib.create_reel(p["name"])
    return {"name": _s(reel.name)}

@_action("get_reels", "List reels in a library")
def _act_get_reels(p):
    libs = _workspace().libraries
    if not libs:
        return []
    lib_name = p.get("library")
    lib = next((l for l in libs if _s(l.name) == lib_name), libs[0])
    return [{"name": _s(r.name)} for r in lib.reels]


# ===========================================================================
# ACTIONS — Clips
# ===========================================================================

@_action("get_clips_in_reel", "List clips in a reel")
def _act_get_clips_in_reel(p):
    for lib in _workspace().libraries:
        if not p.get("library") or _s(lib.name) == p["library"]:
            for reel in lib.reels:
                if _s(reel.name) == p["reel"]:
                    return [{"name": _s(c.name)} for c in reel.clips]
    return []

@_action("get_clip_info", "Get detailed clip metadata")
def _act_get_clip_info(p):
    lib = _find_library(p["library"])
    clip, _ = _find_clip(lib, p.get("reel") or p.get("folder") or "", p["clip"])
    info = {"name": _s(clip.name)}
    for attr in ["duration", "width", "height", "ratio", "bit_depth",
                 "scan_mode", "sample_rate", "start_frame", "frame_rate"]:
        # Flame objects return None for attributes they don't have
        val = getattr(clip, attr, None)
        if val is None:
            continue
        try:
            info[attr] = int(val) if attr in ("width", "height", "duration", "start_frame") else _s(val)
        except (ValueError, TypeError):
            info[attr] = _s(val)
    info["colour_space"] = clip.get_colour_space()
    info["node"] = _wiretap_node(clip)
    try:
        info["rendered"] = bool(clip.is_rendered())
    except Exception:
        pass
    return info

@_action("create_sequence", "Create a sequence in a library")
def _act_create_sequence(p):
    lib = _find_library(p["library"])
    seq = lib.create_sequence(p["name"])
    return {"name": _s(seq.name)}

@_action("get_sequences", "List sequences in a library")
def _act_get_sequences(p):
    lib = _find_library(p["library"])
    return [{"name": _s(s.name)} for s in lib.sequences]

@_action("find_by_name", "Search for any Flame object by name")
def _act_find_by_name(p):
    import flame
    results = flame.find_by_name(p["name"])
    if results is None:
        return []
    return [{"name": _s(r.name) if hasattr(r, "name") else _s(r),
             "type": type(r).__name__} for r in results]


# ===========================================================================
# ACTIONS — Filesystem / Clip Operations (Web UI)
# ===========================================================================

def _find_clip(lib, container_name, clip_name):
    """Find a clip by name in a library container (reel or folder).
    container_name can be a simple name (reel or top-level folder) or a
    slash-separated path through folders, reel groups and reels
    (e.g. 'IN/subfolder1', 'Online Assemble/Sources')."""
    # Check reels first (reels don't nest)
    for reel in lib.reels:
        if _s(reel.name) == container_name:
            for c in reel.clips:
                if _s(c.name) == clip_name:
                    return c, "reel"
    # Try as a folder path (supports nested folders via _find_folder)
    if hasattr(lib, "folders"):
        try:
            folder = _find_folder(lib, container_name)
            if hasattr(folder, "clips"):
                for c in folder.clips:
                    if _s(c.name) == clip_name:
                        return c, "folder"
        except ValueError:
            pass
    # Anywhere else: a reel inside a reel group or a folder
    try:
        node = _resolve_container(lib, container_name)
    except ValueError:
        node = None
    if node is not None:
        for attr in ("clips", "sequences"):
            for c in _children(node, attr):
                if _s(c.name) == clip_name:
                    return c, "reel"
    raise ValueError(f"Clip not found: {clip_name} in {container_name}")

@_action("list_directory", "List files and directories at a filesystem path")
def _act_list_directory(p):
    import os
    path = p.get("path", "/")
    if not os.path.isdir(path):
        raise ValueError(f"Not a directory: {path}")
    entries = []
    try:
        for entry in sorted(os.scandir(path), key=lambda e: (not e.is_dir(), e.name.lower())):
            if entry.name.startswith("."):
                continue
            try:
                size = entry.stat().st_size if entry.is_file() else 0
            except OSError:
                size = 0
            entries.append({"name": entry.name, "path": entry.path,
                            "is_dir": entry.is_dir(), "size": size})
    except PermissionError:
        raise ValueError(f"Permission denied: {path}")
    return {"path": path, "parent": os.path.dirname(path), "entries": entries}

@_action("get_clip_file_path", "Get the filesystem path of a clip")
def _act_get_clip_file_path(p):
    lib = _find_library(p["library"])
    container_name = p.get("folder") or p.get("reel") or p.get("container")
    clip, _ = _find_clip(lib, container_name, p["clip"])
    file_path = ""
    # Try versions → tracks → segments → file_path
    if hasattr(clip, "versions"):
        for ver in clip.versions:
            if hasattr(ver, "tracks"):
                for track in ver.tracks:
                    if hasattr(track, "segments"):
                        for seg in track.segments:
                            if hasattr(seg, "file_path"):
                                file_path = _s(seg.file_path)
                                if file_path:
                                    break
                    if file_path:
                        break
            if file_path:
                break
    # Fallback: open_as_clip_path
    if not file_path and hasattr(clip, "open_as_clip_path"):
        file_path = _s(clip.open_as_clip_path)
    return {"name": _s(clip.name), "file_path": file_path}

@_action("reveal_in_finder", "Reveal a file or folder in the Finder (macOS) or the file manager (Linux)")
def _act_reveal_in_finder(p):
    import subprocess, os, sys
    path = p["path"]
    if not os.path.exists(path):
        raise ValueError(f"Path does not exist: {path}")
    if sys.platform == "darwin":
        subprocess.Popen(["open", path] if os.path.isdir(path) else ["open", "-R", path])
    else:
        # Linux file managers have no common "select this file", so open its folder
        subprocess.Popen(["xdg-open", path if os.path.isdir(path) else os.path.dirname(path)])
    return {"status": "revealed", "path": path}

@_action("delete_clip", "Delete a clip from a reel or folder")
def _act_delete_clip(p):
    import flame
    lib = _find_library(p["library"])
    container_name = p.get("folder") or p.get("reel") or p.get("container")
    clip, _ = _find_clip(lib, container_name, p["clip"])
    flame.delete(clip)
    return {"status": "deleted", "clip": p["clip"]}

@_action("rename_clip", "Rename a clip in a reel or folder")
def _act_rename_clip(p):
    lib = _find_library(p["library"])
    container_name = p.get("folder") or p.get("reel") or p.get("container")
    clip, _ = _find_clip(lib, container_name, p["clip"])
    old_name = _s(clip.name)
    clip.name = p["new_name"]
    return {"name": _s(clip.name), "previous": old_name}

def _find_desktop_clip(reel_group_name, reel_name, clip_name):
    """Find a clip on the desktop by reel group, reel, and clip name."""
    for rg in _desktop().reel_groups:
        if _s(rg.name) == reel_group_name:
            if hasattr(rg, "reels"):
                for reel in rg.reels:
                    if _s(reel.name) == reel_name:
                        for attr in ("clips", "sequences"):
                            for c in _children(reel, attr):
                                if _s(c.name) == clip_name:
                                    return c
                        raise ValueError(f"Clip not found: {clip_name} in reel {reel_name}")
                raise ValueError(f"Reel not found: {reel_name} in reel group {reel_group_name}")
    raise ValueError(f"Reel group not found: {reel_group_name}")

@_action("get_desktop_clip_info", "Get clip info from a desktop reel")
def _act_get_desktop_clip_info(p):
    clip = _find_desktop_clip(p["reel_group"], p["reel"], p["clip"])
    info = {"name": _s(clip.name)}
    for attr in ["duration", "width", "height", "ratio", "bit_depth",
                 "scan_mode", "sample_rate", "start_frame", "frame_rate"]:
        # Flame objects return None for attributes they don't have
        val = getattr(clip, attr, None)
        if val is None:
            continue
        try:
            info[attr] = int(val) if attr in ("width", "height", "duration", "start_frame") else _s(val)
        except (ValueError, TypeError):
            info[attr] = _s(val)
    info["colour_space"] = clip.get_colour_space()
    info["node"] = _wiretap_node(clip)
    try:
        info["rendered"] = bool(clip.is_rendered())
    except Exception:
        pass
    # Also get available attributes for debugging
    info["_attrs"] = [a for a in dir(clip) if not a.startswith("__")]
    return info

@_action("get_reel_group_contents", "List reels and clips in a desktop reel group")
def _act_get_reel_group_contents(p):
    for rg in _desktop().reel_groups:
        if _s(rg.name) == p["name"]:
            reels = []
            reel_list = list(rg.reels) if hasattr(rg, "reels") else []
            for reel in reel_list:
                # Each entry carries its Wiretap node, for thumbnails (GET /thumb)
                clips = [{"name": _s(c.name), "node": _wiretap_node(c)} for c in _children(reel, "clips")]
                sequences = [{"name": _s(c.name), "node": _wiretap_node(c)} for c in _children(reel, "sequences")]
                reels.append({"name": _s(reel.name), "clips": clips, "sequences": sequences})
            return {"name": _s(rg.name), "reels": reels}
    raise ValueError(f"Reel group not found: {p['name']}")


# ===========================================================================
# ACTIONS — Clip Operations (duplicate, reformat, copy, move, etc.)
# ===========================================================================

def _find_any_clip(p):
    """Find a clip by library+container or desktop reel_group+reel.
    Returns (clip, location_type) where location_type is 'library' or 'desktop'."""
    if p.get("reel_group"):
        clip = _find_desktop_clip(p["reel_group"], p["reel"], p["clip"])
        return clip, "desktop"
    else:
        lib = _find_library(p["library"])
        container = p.get("reel") or p.get("folder") or p.get("container")
        clip, _ = _find_clip(lib, container, p["clip"])
        return clip, "library"

def _find_any_destination(p):
    """Find a destination container (reel, folder, or desktop reel) from params."""
    if p.get("dest_reel_group"):
        for rg in _desktop().reel_groups:
            if _s(rg.name) == p["dest_reel_group"]:
                if hasattr(rg, "reels"):
                    for reel in rg.reels:
                        if _s(reel.name) == p["dest_reel"]:
                            return reel
                raise ValueError(f"Reel not found: {p['dest_reel']}")
        raise ValueError(f"Reel group not found: {p['dest_reel_group']}")
    elif p.get("dest_library"):
        lib = _find_library(p["dest_library"])
        dest_name = p.get("dest_reel") or p.get("dest_folder")
        if dest_name:
            for reel in lib.reels:
                if _s(reel.name) == dest_name:
                    return reel
            if hasattr(lib, "folders"):
                try:
                    return _find_folder(lib, dest_name)
                except ValueError:
                    pass
            raise ValueError(f"Destination not found: {dest_name}")
        return lib
    raise ValueError("No destination specified")

@_action("duplicate_clip", "Duplicate a clip (in-place)")
def _act_duplicate_clip(p):
    import flame
    clip, _ = _find_any_clip(p)
    dup = flame.duplicate(clip)
    if p.get("new_name"):
        dup.name = p["new_name"]
    return {"name": _s(dup.name), "original": p["clip"]}

@_action("reformat_clip", "Reformat/resize a clip")
def _act_reformat_clip(p):
    clip, _ = _find_any_clip(p)
    kwargs = {}
    if "width" in p: kwargs["width"] = p["width"]
    if "height" in p: kwargs["height"] = p["height"]
    if "ratio" in p: kwargs["ratio"] = p["ratio"]
    if "bit_depth" in p: kwargs["bit_depth"] = p["bit_depth"]
    if "scan_mode" in p: kwargs["scan_mode"] = p["scan_mode"]
    if "frame_rate" in p: kwargs["frame_rate"] = p["frame_rate"]
    if "resize_mode" in p: kwargs["resize_mode"] = p["resize_mode"]
    clip.reformat(**kwargs)
    info = {"name": _s(clip.name)}
    for attr in ("width", "height", "ratio"):
        if hasattr(clip, attr):
            try: info[attr] = int(getattr(clip, attr)) if attr in ("width", "height") else _s(getattr(clip, attr))
            except: info[attr] = _s(getattr(clip, attr))
    return info

@_action("copy_clip", "Copy a clip to another container")
def _act_copy_clip(p):
    import flame
    clip, _ = _find_any_clip(p)
    dest = _find_any_destination(p)
    copied = flame.media_panel.copy(clip, dest)
    return {"status": "copied", "clip": p["clip"]}

@_action("move_clip", "Move a clip to another container")
def _act_move_clip(p):
    import flame
    clip, _ = _find_any_clip(p)
    dest = _find_any_destination(p)
    flame.media_panel.move(clip, dest)
    return {"status": "moved", "clip": p["clip"]}

@_action("open_clip_as_sequence", "Open a clip as a sequence for timeline editing")
def _act_open_clip_as_sequence(p):
    clip, _ = _find_any_clip(p)
    seq = clip.open_as_sequence()
    return {"name": _s(seq.name), "type": type(seq).__name__}

@_action("change_clip_start_frame", "Change a clip's start frame number")
def _act_change_clip_start_frame(p):
    clip, _ = _find_any_clip(p)
    clip.change_start_frame(p["frame"])
    return {"name": _s(clip.name), "start_frame": p["frame"]}

@_action("set_clip_bit_depth", "Set a clip's bit depth")
def _act_set_clip_bit_depth(p):
    clip, _ = _find_any_clip(p)
    # bit_depth is read-only; a reformat that names only the bit depth keeps the size
    clip.reformat(bit_depth=int(p["bit_depth"]))
    return {"name": _s(clip.name), "bit_depth": _s(clip.bit_depth)}

@_action("render_clip", "Render Timeline FX or Batch FX on a clip")
def _act_render_clip(p):
    clip, _ = _find_any_clip(p)
    kwargs = {}
    if "render_mode" in p: kwargs["render_mode"] = p["render_mode"]
    if "render_option" in p: kwargs["render_option"] = p["render_option"]
    if "render_quality" in p: kwargs["render_quality"] = p["render_quality"]
    if "effect_type" in p: kwargs["effect_type"] = p["effect_type"]
    clip.render(**kwargs)
    return {"status": "render_started", "clip": _s(clip.name)}

@_action("is_clip_rendered", "Check if a clip's effects are rendered")
def _act_is_clip_rendered(p):
    clip, _ = _find_any_clip(p)
    return {"name": _s(clip.name), "rendered": clip.is_rendered()}

@_action("flush_clip_renders", "Flush rendered media for a clip")
def _act_flush_clip_renders(p):
    clip, _ = _find_any_clip(p)
    clip.flush_renders()
    return {"status": "flushed", "clip": _s(clip.name)}

@_action("cache_clip_media", "Cache media for a clip")
def _act_cache_clip_media(p):
    clip, _ = _find_any_clip(p)
    clip.cache_media()
    return {"status": "cached", "clip": _s(clip.name)}

@_action("set_clip_in_mark", "Set a clip's in mark")
def _act_set_clip_in_mark(p):
    import flame
    clip, _ = _find_any_clip(p)
    if isinstance(p["frame"], str):
        clip.in_mark = flame.PyTime(p["frame"], p.get("frame_rate", "23.976 fps"))
    else:
        clip.in_mark = p["frame"]
    return {"name": _s(clip.name), "in_mark": str(clip.in_mark)}

@_action("set_clip_out_mark", "Set a clip's out mark")
def _act_set_clip_out_mark(p):
    import flame
    clip, _ = _find_any_clip(p)
    if isinstance(p["frame"], str):
        clip.out_mark = flame.PyTime(p["frame"], p.get("frame_rate", "23.976 fps"))
    else:
        clip.out_mark = p["frame"]
    return {"name": _s(clip.name), "out_mark": str(clip.out_mark)}

@_action("delete_object", "Delete any Flame object (clip, reel, folder, batch group, etc.)")
def _act_delete_object(p):
    import flame
    # Try to find the object
    if p.get("reel_group") and p.get("reel") and p.get("clip"):
        obj = _find_desktop_clip(p["reel_group"], p["reel"], p["clip"])
    elif p.get("library") and (p.get("reel") or p.get("folder")) and p.get("clip"):
        obj, _ = _find_any_clip(p)
    elif p.get("library") and p.get("reel"):
        lib = _find_library(p["library"])
        obj = None
        for r in lib.reels:
            if _s(r.name) == p["reel"]:
                obj = r
                break
        if obj is None:
            raise ValueError(f"Reel not found: {p['reel']}")
    elif p.get("library") and p.get("folder"):
        lib = _find_library(p["library"])
        obj = _find_folder(lib, p["folder"])
    elif p.get("batch_group"):
        obj = None
        for bg in _desktop().batch_groups:
            if _s(bg.name) == p["batch_group"]:
                obj = bg
                break
        if obj is None:
            raise ValueError(f"Batch group not found: {p['batch_group']}")
    else:
        raise ValueError("Insufficient params to identify object to delete")
    name = _s(obj.name) if hasattr(obj, "name") else str(obj)
    flame.delete(obj)
    return {"status": "deleted", "name": name}


# ===========================================================================
# ACTIONS — Sequence / Timeline Operations
# ===========================================================================

def _find_sequence(p):
    """Find a sequence in a library container or desktop reel."""
    if p.get("reel_group"):
        for rg in _desktop().reel_groups:
            if _s(rg.name) == p["reel_group"]:
                for reel in rg.reels:
                    if _s(reel.name) == p["reel"]:
                        if hasattr(reel, "sequences"):
                            for s in reel.sequences:
                                if _s(s.name) == p["sequence"]:
                                    return s
                        raise ValueError(f"Sequence not found: {p['sequence']}")
        raise ValueError(f"Reel group not found: {p['reel_group']}")
    lib = _find_library(p["library"])
    container = p.get("reel") or p.get("folder")
    if container:
        for reel in lib.reels:
            if _s(reel.name) == container:
                if hasattr(reel, "sequences"):
                    for s in reel.sequences:
                        if _s(s.name) == p["sequence"]:
                            return s
                if hasattr(reel, "clips"):
                    for c in reel.clips:
                        if _s(c.name) == p["sequence"]:
                            return c
        if hasattr(lib, "folders"):
            try:
                folder = _find_folder(lib, container)
                if hasattr(folder, "sequences"):
                    for s in folder.sequences:
                        if _s(s.name) == p["sequence"]:
                            return s
            except ValueError:
                pass
    else:
        if hasattr(lib, "sequences"):
            for s in lib.sequences:
                if _s(s.name) == p["sequence"]:
                    return s
    raise ValueError(f"Sequence not found: {p['sequence']}")

@_action("create_sequence_in_reel", "Create a new empty sequence in a reel")
def _act_create_sequence_in_reel(p):
    if p.get("reel_group"):
        for rg in _desktop().reel_groups:
            if _s(rg.name) == p["reel_group"]:
                for reel in rg.reels:
                    if _s(reel.name) == p["reel"]:
                        seq = reel.create_sequence(p["name"])
                        return {"name": _s(seq.name)}
                raise ValueError(f"Reel not found: {p['reel']}")
        raise ValueError(f"Reel group not found: {p['reel_group']}")
    lib = _find_library(p["library"])
    for reel in lib.reels:
        if _s(reel.name) == p["reel"]:
            seq = reel.create_sequence(p["name"])
            return {"name": _s(seq.name)}
    raise ValueError(f"Reel not found: {p['reel']}")

@_action("get_sequence_structure", "Get the version/track/segment hierarchy of a sequence or clip")
def _act_get_sequence_structure(p):
    seq = _find_sequence(p)
    result = {"name": _s(seq.name), "type": type(seq).__name__, "versions": []}
    for attr in ("duration", "width", "height", "frame_rate"):
        if hasattr(seq, attr):
            try: result[attr] = int(getattr(seq, attr)) if attr in ("duration", "width", "height") else _s(getattr(seq, attr))
            except: result[attr] = _s(getattr(seq, attr))
    if hasattr(seq, "versions"):
        for vi, ver in enumerate(seq.versions):
            ver_info = {"index": vi, "name": _safe(ver, "name"), "tracks": []}
            if hasattr(ver, "tracks"):
                for ti, track in enumerate(ver.tracks):
                    track_info = {"index": ti, "name": _safe(track, "name"), "segments": []}
                    if hasattr(track, "segments"):
                        for si, seg in enumerate(track.segments):
                            seg_info = {"index": si, "name": _safe(seg, "name"), "type": type(seg).__name__}
                            for sa in ("record_in", "record_out", "record_duration",
                                       "source_in", "source_out", "source_duration",
                                       "head", "tail", "file_path", "shot_name", "tape_name"):
                                if hasattr(seg, sa):
                                    seg_info[sa] = _s(getattr(seg, sa))
                            track_info["segments"].append(seg_info)
                    ver_info["tracks"].append(track_info)
            result["versions"].append(ver_info)
    return result

@_action("get_segment_info", "Get detailed info about a specific segment")
def _act_get_segment_info(p):
    seq = _find_sequence(p)
    vi = p.get("version_index", 0)
    ti = p.get("track_index", 0)
    si = p["segment_index"]
    ver = seq.versions[vi]
    track = ver.tracks[ti]
    seg = track.segments[si]
    info = {"name": _safe(seg, "name"), "type": type(seg).__name__}
    for attr in ("record_in", "record_out", "record_duration",
                 "source_in", "source_out", "source_duration",
                 "head", "tail", "file_path", "shot_name", "tape_name",
                 "colour_space", "bit_depth", "width", "height",
                 "start_frame", "end_frame", "duration"):
        if hasattr(seg, attr):
            info[attr] = _s(getattr(seg, attr))
    info["_attrs"] = [a for a in dir(seg) if not a.startswith("__")]
    return info

@_action("timeline_insert", "Insert a clip into a sequence track at a position")
def _act_timeline_insert(p):
    import flame
    seq = _find_sequence(p)
    clip, _ = _find_any_clip(p)
    vi = p.get("version_index", 0)
    ti = p.get("track_index", 0)
    position = p.get("position", 0)
    ver = seq.versions[vi]
    track = ver.tracks[ti]
    if isinstance(position, str):
        time = flame.PyTime(position, p.get("frame_rate", "23.976 fps"))
    else:
        # PyTime counts frames from 1; position 0 is the first frame
        time = flame.PyTime(int(position) + 1)
    if not seq.insert(clip, time, track):
        raise RuntimeError("Flame refused the insert")
    return {"status": "inserted", "position": position}

@_action("timeline_overwrite", "Overwrite a clip onto a sequence track at a position")
def _act_timeline_overwrite(p):
    import flame
    seq = _find_sequence(p)
    clip, _ = _find_any_clip(p)
    vi = p.get("version_index", 0)
    ti = p.get("track_index", 0)
    position = p.get("position", 0)
    ver = seq.versions[vi]
    track = ver.tracks[ti]
    if isinstance(position, str):
        time = flame.PyTime(position, p.get("frame_rate", "23.976 fps"))
    else:
        # PyTime counts frames from 1; position 0 is the first frame
        time = flame.PyTime(int(position) + 1)
    if not seq.overwrite(clip, time, track):
        raise RuntimeError("Flame refused the overwrite")
    return {"status": "overwritten", "position": position}

@_action("trim_segment_head", "Trim frames from a segment's head (start)")
def _act_trim_segment_head(p):
    seq = _find_sequence(p)
    vi = p.get("version_index", 0)
    ti = p.get("track_index", 0)
    seg = seq.versions[vi].tracks[ti].segments[p["segment_index"]]
    before = (_s(seg.head), _s(seg.tail))
    seg.trim_head(p["frames"])
    if p["frames"] and (_s(seg.head), _s(seg.tail)) == before:
        raise RuntimeError("Flame did not apply the trim; a neighbouring segment or the end of the source media may be in the way")
    return {"status": "trimmed", "head": _s(seg.head), "tail": _s(seg.tail),
            "record_in": _s(seg.record_in), "record_out": _s(seg.record_out)}

@_action("trim_segment_tail", "Trim frames from a segment's tail (end)")
def _act_trim_segment_tail(p):
    seq = _find_sequence(p)
    vi = p.get("version_index", 0)
    ti = p.get("track_index", 0)
    seg = seq.versions[vi].tracks[ti].segments[p["segment_index"]]
    before = (_s(seg.head), _s(seg.tail))
    seg.trim_tail(p["frames"])
    if p["frames"] and (_s(seg.head), _s(seg.tail)) == before:
        raise RuntimeError("Flame did not apply the trim; a neighbouring segment or the end of the source media may be in the way")
    return {"status": "trimmed", "head": _s(seg.head), "tail": _s(seg.tail),
            "record_in": _s(seg.record_in), "record_out": _s(seg.record_out)}

@_action("slip_segment", "Slip a segment's source content")
def _act_slip_segment(p):
    seq = _find_sequence(p)
    vi = p.get("version_index", 0)
    ti = p.get("track_index", 0)
    seg = seq.versions[vi].tracks[ti].segments[p["segment_index"]]
    seg.slip(p["frames"])
    return {"status": "slipped", "frames": p["frames"]}

@_action("smart_replace_segment", "Smart-replace a segment with a new clip")
def _act_smart_replace_segment(p):
    seq = _find_sequence(p)
    new_clip, _ = _find_any_clip(p)
    vi = p.get("version_index", 0)
    ti = p.get("track_index", 0)
    seg = seq.versions[vi].tracks[ti].segments[p["segment_index"]]
    seg.smart_replace(new_clip)
    return {"status": "replaced"}


# ===========================================================================
# ACTIONS — Segment Effects and Markers
# ===========================================================================

@_action("create_segment_effect", "Add a Timeline FX effect to a segment")
def _act_create_segment_effect(p):
    seq = _find_sequence(p)
    vi = p.get("version_index", 0)
    ti = p.get("track_index", 0)
    seg = seq.versions[vi].tracks[ti].segments[p["segment_index"]]
    kwargs = {}
    if "sub_type" in p:
        effect = seg.create_effect(p["effect_type"], p["sub_type"])
    else:
        effect = seg.create_effect(p["effect_type"])
    return {"status": "created", "effect_type": p["effect_type"]}

@_action("get_segment_effect_types", "Get available Timeline FX types for a segment")
def _act_get_segment_effect_types(p):
    seq = _find_sequence(p)
    vi = p.get("version_index", 0)
    ti = p.get("track_index", 0)
    seg = seq.versions[vi].tracks[ti].segments[p["segment_index"]]
    return {"types": list(seg.effect_types) if hasattr(seg, "effect_types") else []}

@_action("get_segment_effects", "List effects on a segment")
def _act_get_segment_effects(p):
    seq = _find_sequence(p)
    vi = p.get("version_index", 0)
    ti = p.get("track_index", 0)
    seg = seq.versions[vi].tracks[ti].segments[p["segment_index"]]
    effects = []
    if hasattr(seg, "effects"):
        for e in seg.effects:
            effects.append({"type": _safe(e, "type"), "bypass": getattr(e, "bypass", None)})
    return {"effects": effects}

@_action("create_marker", "Create a marker on a clip or sequence")
def _act_create_marker(p):
    seq = _find_sequence(p) if p.get("sequence") else _find_any_clip(p)[0]
    marker = seq.create_marker(p["frame"])
    if p.get("name"):
        marker.name = p["name"]
    if p.get("comment"):
        marker.comment = p["comment"]
    if p.get("colour"):
        marker.colour = tuple(p["colour"])
    return {"status": "created", "frame": p["frame"]}

@_action("get_markers", "Get all markers on a clip or sequence")
def _act_get_markers(p):
    seq = _find_sequence(p) if p.get("sequence") else _find_any_clip(p)[0]
    markers = []
    if hasattr(seq, "markers"):
        for m in seq.markers:
            markers.append({
                "name": _safe(m, "name"),
                "comment": _safe(m, "comment"),
                "location": _s(m.location) if hasattr(m, "location") else None,
            })
    return {"markers": markers}


# ===========================================================================
# ACTIONS — Desktop Reel Operations
# ===========================================================================

@_action("create_desktop_reel", "Create a reel in a desktop reel group")
def _act_create_desktop_reel(p):
    for rg in _desktop().reel_groups:
        if _s(rg.name) == p["reel_group"]:
            reel = rg.create_reel(p["name"])
            return {"name": _s(reel.name)}
    raise ValueError(f"Reel group not found: {p['reel_group']}")

@_action("rename_desktop_reel", "Rename a reel in a desktop reel group")
def _act_rename_desktop_reel(p):
    for rg in _desktop().reel_groups:
        if _s(rg.name) == p["reel_group"]:
            for reel in rg.reels:
                if _s(reel.name) == p["reel"]:
                    old = _s(reel.name)
                    reel.name = p["new_name"]
                    return {"name": _s(reel.name), "previous": old}
            raise ValueError(f"Reel not found: {p['reel']}")
    raise ValueError(f"Reel group not found: {p['reel_group']}")

@_action("rename_reel_group", "Rename a desktop reel group")
def _act_rename_reel_group(p):
    for rg in _desktop().reel_groups:
        if _s(rg.name) == p["name"]:
            old = _s(rg.name)
            rg.name = p["new_name"]
            return {"name": _s(rg.name), "previous": old}
    raise ValueError(f"Reel group not found: {p['name']}")


# ===========================================================================
# ACTIONS — Rename / Container Operations
# ===========================================================================

@_action("rename_reel", "Rename a reel in a library")
def _act_rename_reel(p):
    lib = _find_library(p["library"])
    for reel in lib.reels:
        if _s(reel.name) == p["reel"]:
            old = _s(reel.name)
            reel.name = p["new_name"]
            return {"name": _s(reel.name), "previous": old}
    raise ValueError(f"Reel not found: {p['reel']}")

@_action("rename_folder", "Rename a folder in a library")
def _act_rename_folder(p):
    lib = _find_library(p["library"])
    folder = _find_folder(lib, p["folder"])
    old = _s(folder.name)
    folder.name = p["new_name"]
    return {"name": _s(folder.name), "previous": old}

@_action("rename_batch_group", "Rename a batch group on the desktop")
def _act_rename_batch_group(p):
    for bg in _desktop().batch_groups:
        if _s(bg.name) == p["name"]:
            old = _s(bg.name)
            bg.name = p["new_name"]
            return {"name": _s(bg.name), "previous": old}
    raise ValueError(f"Batch group not found: {p['name']}")


# ===========================================================================
# ACTIONS — Export
# ===========================================================================

@_action("export_clip", "Export a clip using an export preset")
def _act_export_clip(p):
    import flame
    import os
    clip, _ = _find_any_clip(p)
    if not os.path.isfile(p["preset_path"]):
        raise ValueError(f"Preset not found: {p['preset_path']}")
    if not p.get("destination_path"):
        raise ValueError("destination_path is required")
    if not os.path.isdir(p["destination_path"]):
        raise ValueError(f"Destination folder not found: {p['destination_path']}")
    exporter = flame.PyExporter()
    exporter.foreground = p.get("foreground", True)
    exporter.export_between_marks = p.get("export_between_marks", False)
    exporter.export(clip, p["preset_path"], p["destination_path"])
    return {"status": "exported", "clip": _s(clip.name), "destination_path": p["destination_path"]}

@_action("list_export_presets", "List available export preset files")
def _act_list_export_presets(p):
    import flame, os
    vis = flame.PyExporter.PresetVisibility
    exporter = flame.PyExporter()
    presets = []
    for name in ("Project", "Shared", "User", "Autodesk"):
        base = exporter.get_presets_base_dir(getattr(vis, name))
        if base and os.path.isdir(base):
            for root, dirs, files in os.walk(base):
                for f in sorted(files):
                    if f.endswith(".xml"):
                        presets.append(os.path.join(root, f))
    return {"presets": presets}


# ===========================================================================
# ACTIONS — View switching / Desktop display
# ===========================================================================

@_action("set_desktop_reels_view", "Switch desktop view to show reels (optional: specific batch reels)")
def _act_set_desktop_reels_view(p):
    ws = _workspace()
    if p.get("batch_group"):
        for bg in _desktop().batch_groups:
            if _s(bg.name) == p["batch_group"]:
                ws.set_desktop_reels(bg)
                return {"status": "set", "batch_group": p["batch_group"]}
        raise ValueError(f"Batch group not found: {p['batch_group']}")
    ws.set_desktop_reels()
    return {"status": "set"}

@_action("set_freeform_view", "Switch workspace to freeform view")
def _act_set_freeform_view(p):
    ws = _workspace()
    if p.get("library"):
        lib = _find_library(p["library"])
        ws.set_freeform(lib)
        return {"status": "set", "library": p["library"]}
    ws.set_freeform()
    return {"status": "set"}


# ===========================================================================
# ACTIONS — Media import
# ===========================================================================

@_action("import_clip", "Import a media file into a reel or folder")
def _act_import_clip(p):
    import flame
    ws = _workspace()
    dest_name = p.get("destination")
    dest = None
    # Search folders first, then reels
    for lib in ws.libraries:
        if hasattr(lib, "folders"):
            for folder in lib.folders:
                if _s(folder.name) == dest_name:
                    dest = folder
                    break
        if not dest:
            for reel in lib.reels:
                if _s(reel.name) == dest_name:
                    dest = reel
                    break
        if dest:
            break
    if dest is None:
        libs = ws.libraries
        dest = libs[0].reels[0] if libs and libs[0].reels else (libs[0] if libs else None)
    clips = flame.import_clips(p["path"], dest)
    return [_s(c.name) for c in (clips or [])]


# ===========================================================================
# ACTIONS — Batch groups
# ===========================================================================

@_action("get_batch_groups", "List batch groups on the desktop")
def _act_get_batch_groups(p):
    return [{"name": _s(bg.name)} for bg in _desktop().batch_groups]

@_action("create_batch_group", "Create a new batch group")
def _act_create_batch_group(p):
    kwargs = {
        "start_frame": p.get("start_frame", 1),
        "duration": p.get("duration", 100),
    }
    bg = _desktop().create_batch_group(p["name"], **kwargs)
    return {"name": _s(bg.name)}

@_action("render_batch_group", "Render a batch group by name")
def _act_render_batch_group(p):
    for bg in _desktop().batch_groups:
        if _s(bg.name) == p["name"]:
            bg.render()
            return {"status": "render_started", "batch_group": p["name"]}
    raise ValueError(f"Batch group not found: {p['name']}")

# Render and Write File nodes have no names to rely on (Write File nodes are often
# unnamed, and copies of a Render node share its name), so each is identified by
# its place in batch.nodes, its type and its schematic position. A batch edited
# since the list was read no longer matches, and the render is refused.
_RENDER_NODE_TYPES = {"PyRenderNode": "Render", "PyWriteFileNode": "Write File"}
_RENDER_OPTIONS = ("Foreground", "Background Reactor", "Burn")

def _batch_by_name(name):
    import flame
    if not name:
        if not getattr(flame, "batch", None) or not flame.batch.opened:
            raise RuntimeError("No batch group is open. Name one, or open it first.")
        return flame.batch
    for bg in _desktop().batch_groups:
        if _s(bg.name) == name:
            return bg
    raise ValueError(f"Batch group not found: {name}")

def _render_nodes(batch):
    """[(id, node)] for the Render and Write File nodes of a batch, in schematic order."""
    out = []
    for i, n in enumerate(batch.nodes or []):
        kind = _RENDER_NODE_TYPES.get(type(n).__name__)
        if kind:
            out.append((f"{i}:{kind}:{_safe(n, 'pos_x')}:{_safe(n, 'pos_y')}", n))
    return out

def _attr_value(n, attr):
    v = getattr(n, attr, None)
    if v is None:
        return None
    return v.get_value() if hasattr(v, "get_value") else v

@_action("get_batch_render_nodes", "List the Render and Write File nodes of a batch group, with ids for render_batch_nodes")
def _act_get_batch_render_nodes(p):
    batch = _batch_by_name(p.get("name", ""))
    nodes = []
    for node_id, n in _render_nodes(batch):
        kind = _RENDER_NODE_TYPES[type(n).__name__]
        entry = {"id": node_id, "type": kind, "name": _safe(n, "name"),
                 "bypass": bool(_attr_value(n, "bypass")),
                 "folder": _s(_attr_value(n, "schematic_colour_label") or ""),
                 "colour": _node_colour(n),
                 "range_start": _safe(n, "range_start"), "range_end": _safe(n, "range_end"),
                 "shot_name": _safe(n, "shot_name"),
                 "pos": [_safe(n, "pos_x"), _safe(n, "pos_y")]}
        if kind == "Write File":
            try:
                entry["path"] = _s(n.get_resolved_media_path())
            except Exception:
                entry["path"] = _safe(n, "media_path")
            entry["file_type"] = _safe(n, "file_type")
        else:
            dest = _attr_value(n, "destination")
            entry["destination"] = " / ".join(_s(d) for d in dest) if isinstance(dest, (tuple, list)) else _s(dest)
        nodes.append(entry)
    # Folder choices: labels already on nodes in this batch, then Flame's presets
    in_use = _labels_in_use(batch)
    labels = [{"name": k, "colour": v, "source": "batch"} for k, v in sorted(in_use.items(), key=lambda kv: kv[0].lower())]
    labels += [dict(p, source="preset") for p in _preset_labels() if p["name"] not in in_use]
    return {"batch_group": _s(batch.name), "nodes": nodes, "render_options": list(_RENDER_OPTIONS),
            "labels": labels}

# Render folders: a node's folder is its schematic colour label, so it shows on the
# node in Flame and is saved with the batch setup. A folder also colours its nodes.
_NO_COLOUR = (0.0, 0.0, 0.0)
_FOLDER_COLOURS = [(0.55, 0.33, 0.12), (0.18, 0.40, 0.55), (0.25, 0.48, 0.25), (0.50, 0.22, 0.42),
                   (0.52, 0.47, 0.15), (0.15, 0.45, 0.42), (0.55, 0.20, 0.20), (0.35, 0.30, 0.55)]

# Flame's preset colour labels: the "Batch" list in colour_coding.cfg, which a site
# can rename. Flame finds that file through sysconfig.cfg, which may point to a
# shared sysconfig.cfg whose configuration_files name it; the bridge follows the
# same chain. Read on each call; the files are small.
_SYSCONFIG = "/opt/Autodesk/cfg/sysconfig.cfg"
_DEFAULT_COLOUR_CODING = "/opt/Autodesk/cfg/colour_coding.cfg"

def _find_key(obj, key):
    if isinstance(obj, dict):
        if key in obj:
            return obj[key]
        for v in obj.values():
            found = _find_key(v, key)
            if found is not None:
                return found
    return None

def _colour_coding_path():
    if os.environ.get("FIRESTORM_COLOUR_CODING"):
        return os.environ["FIRESTORM_COLOUR_CODING"]
    path, seen = _SYSCONFIG, set()
    while path and path not in seen and os.path.isfile(path):
        seen.add(path)
        try:
            with open(path) as f:
                cfg = json.load(f)
        except (OSError, ValueError):
            break
        files = _find_key(cfg, "configuration_files")
        if isinstance(files, dict) and files.get("colour_coding"):
            return files["colour_coding"]
        versions = _find_key(cfg, "versions")
        path = next(iter(versions.values()), None) if isinstance(versions, dict) and versions else None
    return _DEFAULT_COLOUR_CODING

def _preset_labels():
    try:
        with open(_colour_coding_path()) as f:
            entries = json.load(f).get("Batch") or []
        return [{"name": e["Name"], "colour": [round(float(e["Colour"][k]), 4) for k in "rgb"]}
                for e in entries if e.get("Name")]
    except (OSError, ValueError, KeyError, TypeError):
        return []

def _labels_in_use(batch):
    """{label: colour} for every node in the batch that has a schematic colour label."""
    used = {}
    for n in batch.nodes or []:
        try:
            label = _s(_attr_value(n, "schematic_colour_label") or "")
        except Exception:
            continue
        if label and label not in used:
            used[label] = _node_colour(n)
    return used

def _node_colour(n):
    v = _attr_value(n, "schematic_colour")
    try:
        return [round(float(c), 4) for c in v]
    except (TypeError, ValueError):
        return None

@_action("set_batch_node_folder", "Put Render and Write File nodes in a render folder (their schematic colour label), or take them out")
def _act_set_batch_node_folder(p):
    batch = _batch_by_name(p.get("name", ""))
    folder = (p.get("folder") or "").strip()
    nodes = _render_nodes(batch)
    by_id = dict(nodes)
    wanted = list(dict.fromkeys(p.get("nodes") or []))
    if not wanted:
        raise ValueError("No nodes chosen")
    missing = [w for w in wanted if w not in by_id]
    if missing:
        raise ValueError("The batch has changed since its nodes were listed (no match for "
                         + ", ".join(missing) + "). List them again.")
    colour = _NO_COLOUR
    if folder:
        # The colour the label already has on another node (so one changed in Flame
        # carries over), else Flame's preset of that name, else one from the palette
        wanted_nodes = {id(by_id[w]) for w in wanted}
        used = []
        for n in batch.nodes or []:
            if id(n) in wanted_nodes:
                continue
            try:
                if _s(_attr_value(n, "schematic_colour_label") or "") == folder:
                    used.append(_node_colour(n))
            except Exception:
                continue
        used = [c for c in used if c and tuple(c) != _NO_COLOUR]
        preset = next((p["colour"] for p in _preset_labels() if p["name"].lower() == folder.lower()), None)
        if used:
            colour = tuple(used[0])
        elif preset:
            colour = tuple(preset)
        else:
            taken = {tuple(_node_colour(n) or ()) for _, n in nodes}
            free = [c for c in _FOLDER_COLOURS if c not in taken]
            colour = (free or _FOLDER_COLOURS)[sum(map(ord, folder)) % len(free or _FOLDER_COLOURS)]
    problems = []
    for node_id in wanted:
        n = by_id[node_id]
        # Colour first: setting schematic_colour clears the colour label (seen on 2027.2)
        before = _node_colour(n)
        before_label = _s(_attr_value(n, "schematic_colour_label") or "")
        try:
            n.schematic_colour.set_value(colour)
        except Exception as exc:
            problems.append(f"{node_id}: colour not set ({exc})")
        try:
            n.schematic_colour_label.set_value(folder)
        except Exception as exc:
            # Some Flame builds take only the colour coding table's labels. The label is
            # the same for every node, so this is the first node: put it back as it was,
            # colour then label (setting the colour cleared the label it had)
            try:
                if before is not None:
                    n.schematic_colour.set_value(tuple(before))
                if before_label:
                    n.schematic_colour_label.set_value(before_label)
            except Exception:
                pass
            presets = ", ".join(pr["name"] for pr in _preset_labels())
            raise ValueError(f"Flame refused the folder name '{folder}' ({exc}). This Flame "
                             "accepts only the Batch labels of its colour coding table"
                             + (f": {presets}." if presets else ".")) from None
        if _s(_attr_value(n, "schematic_colour_label") or "") != folder:
            problems.append(f"{node_id}: label not taken")
    return {"folder": folder, "nodes": wanted, "colour": list(colour), "problems": problems}

# A render that has changed Bypass (and render_frames, a Write File's settings) puts them
# back only when it ends. Another started before then would take those changes as the
# state to restore, and render the wrong nodes: so one at a time.
_batch_renders_pending = 0   # render_batch_nodes renders scheduled and not yet ended

def _render_in_progress():
    """What is still to end before another render may change Bypass, or None."""
    with _render_jobs_lock:
        busy = [j["job_id"] for j in _render_jobs.values() if j["state"] in ("queued", "running")]
        if busy:
            return (f"Render job {busy[0]} has not ended yet; start the next render when "
                    "get_render_job no longer says queued or running. Nothing was changed.")
        if _batch_renders_pending:
            return ("A render_batch_nodes render has not ended yet; start the next render when "
                    "the Action Log shows it finished. Nothing was changed.")
    return None

@_action("render_batch_nodes", "Render only the chosen Render and Write File nodes of a batch group")
def _act_render_batch_nodes(p):
    import flame
    batch = _batch_by_name(p.get("name", ""))
    option = p.get("render_option") or "Foreground"
    if option not in _RENDER_OPTIONS:
        raise ValueError(f"render_option must be one of {', '.join(_RENDER_OPTIONS)}")
    wanted = list(dict.fromkeys(p.get("nodes") or []))
    if not wanted:
        raise ValueError("No nodes chosen")
    nodes = _render_nodes(batch)
    by_id = dict(nodes)
    missing = [w for w in wanted if w not in by_id]
    if missing:
        raise ValueError("The batch has changed since its nodes were listed (no match for "
                         + ", ".join(missing) + "). List them again.")
    batch_name = _s(batch.name)
    global _batch_renders_pending
    busy = _render_in_progress()
    if busy:
        raise RuntimeError(busy)

    # Bypass is the only switch Flame's render() respects: every Render and Write File
    # node not bypassed renders. Bypass the others for this render, then put each
    # node back the way it was.
    original = {node_id: bool(_attr_value(n, "bypass")) for node_id, n in nodes}
    def apply(state):
        for node_id, n in nodes:
            if bool(_attr_value(n, "bypass")) != state[node_id]:
                n.bypass.set_value(state[node_id])
    wanted_state = {node_id: node_id not in wanted for node_id, _ in nodes}
    with _render_jobs_lock:
        _batch_renders_pending += 1
    scheduled = False
    try:
        apply(wanted_state)
        check = {node_id: bool(_attr_value(n, "bypass")) for node_id, n in nodes}
        if check != wanted_state:
            apply(original)
            raise RuntimeError("Flame did not take the Bypass changes; nothing was rendered.")
        _schedule_batch_render(batch, batch_name, option, apply, original)
        scheduled = True
    finally:
        if not scheduled:
            try:    # nothing will run to put Bypass back, so do it here
                apply(original)
            except Exception as exc:
                print(f"[Firestorm] render_batch_nodes {batch_name}: could not restore Bypass ({exc})")
            with _render_jobs_lock:
                _batch_renders_pending -= 1
    return {"status": "render_started", "batch_group": batch_name, "render_option": option,
            "rendering": wanted, "skipped": [i for i, _ in nodes if i not in wanted],
            "note": "Bypass is restored on every node when the render ends; the Action Log records the result."}

def _schedule_batch_render(batch, batch_name, option, apply, original):
    import flame

    def run():
        global _batch_renders_pending
        t0 = time.time()
        entry = {"time": time.strftime("%H:%M:%S"), "action": f"render_batch_nodes ({batch_name}, finished)"}
        try:
            ok = batch.render(render_option=option)
            entry["status"] = "ok" if ok is not False else "error"
            if ok is False:
                entry["error"] = "Flame's render() returned False"
        except Exception as exc:
            entry.update(status="error", error=str(exc))
        finally:
            try:
                try:
                    apply(original)
                except Exception as exc:
                    entry.update(status="error", error=f"{entry.get('error', '')} Could not restore Bypass: {exc}".strip())
                entry["ms"] = int((time.time() - t0) * 1000)
                _action_log.append(entry)
                print(f"[Firestorm] render_batch_nodes {batch_name}: {entry['status']} {entry.get('error', '')}")
            finally:
                with _render_jobs_lock:
                    _batch_renders_pending -= 1

    # A Foreground render holds Flame's main thread until it is done, longer than a
    # bridge request may wait, so it starts once this request has been answered.
    flame.schedule_idle_event(run)

# Render jobs: render_frames renders some frames of one Write File node into a new
# folder and returns a job id at once; get_render_job reports on it. Flame gives no
# progress callback, so progress is the number of files in that folder. Jobs live in
# memory, the last _RENDER_JOBS_MAX of them.
# media_path, range_start and range_end are the attributes get_batch_render_nodes reads;
# version_number is the real attribute name (checked on 2027.2).
_WRITE_ATTRS = ("media_path", "version_number", "range_start", "range_end")
_RENDER_JOBS_MAX = 50
_MD5_BUDGET = 1 << 30      # bytes hashed per get_render_job call; the rest on the next call
_RENDER_FOLDER_MODE = 0o775  # set explicitly: Flame runs with umask 0
_render_jobs = {}            # job id -> job, oldest first
_render_jobs_lock = threading.Lock()

def _parse_frames(frames):
    """(start, end) from a frame number (1001) or a range ("1001-1010")."""
    if isinstance(frames, int) and not isinstance(frames, bool):
        frames = str(frames)
    m = re.fullmatch(r"\s*(\d+)\s*(?:-\s*(\d+)\s*)?", frames if isinstance(frames, str) else "")
    if not m:
        raise ValueError(f"frames must be a frame number (1001) or a range (1001-1010), not {frames!r}")
    start = int(m.group(1))
    end = int(m.group(2)) if m.group(2) is not None else start
    if end < start:
        raise ValueError(f"frames: the range ends ({end}) before it starts ({start})")
    return start, end

def _set_attr(n, attr, value):
    a = getattr(n, attr, None)
    if hasattr(a, "set_value"):
        a.set_value(value)
    else:
        setattr(n, attr, value)

def _num(v):
    try:
        return int(float(_s(v)))
    except (TypeError, ValueError):
        return None

def _set_range(n, start, end):
    # Set the end first when the new start lies past the current end, so the range
    # never ends before it starts on the way
    cur_end = _num(_attr_value(n, "range_end"))
    if cur_end is not None and _num(start) is not None and _num(start) > cur_end:
        _set_attr(n, "range_end", end)
        _set_attr(n, "range_start", start)
    else:
        _set_attr(n, "range_start", start)
        _set_attr(n, "range_end", end)

def _write_differences(n, want):
    """['attr: asked x, Flame has y'] for each Write File attribute that isn't as asked."""
    out = []
    for a, v in want.items():
        got = _attr_value(n, a)
        same = (_s(got).rstrip("/") == _s(v).rstrip("/")) if a == "media_path" else (_num(got) == _num(v))
        if not same:
            out.append(f"{a}: asked {_s(v)!r}, Flame has {_s(got)!r}")
    return out

def _restore_render_state(n, before, nodes, bypass_before):
    """Put the Write File's attributes and every node's Bypass back; [problems]."""
    problems = []
    for step in (lambda: _set_attr(n, "media_path", before["media_path"]),
                 lambda: _set_attr(n, "version_number", before["version_number"]),
                 lambda: _set_range(n, before["range_start"], before["range_end"])):
        try:
            step()
        except Exception as exc:
            problems.append(str(exc))
    try:
        problems += _write_differences(n, before)
    except Exception as exc:    # e.g. the node was deleted while it rendered
        problems.append(f"the Write File node could not be read back ({exc})")
    for node_id, node in nodes:
        try:
            if bool(_attr_value(node, "bypass")) != bypass_before[node_id]:
                node.bypass.set_value(bypass_before[node_id])
            if bool(_attr_value(node, "bypass")) != bypass_before[node_id]:
                problems.append(f"{node_id}: Bypass not restored")
        except Exception as exc:
            problems.append(f"{node_id}: Bypass not restored ({exc})")
    return problems

@_action("render_frames", "Render frames of one Write File node into a new folder, as a job that get_render_job reports on")
def _act_render_frames(p):
    import flame
    batch = _batch_by_name(p.get("name", ""))
    option = p.get("render_option") or "Foreground"
    if option not in _RENDER_OPTIONS:
        raise ValueError(f"render_option must be one of {', '.join(_RENDER_OPTIONS)}")
    start, end = _parse_frames(p.get("frames"))
    version = p.get("version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 0:
        raise ValueError(f"version must be a whole number, 0 or more, not {version!r}")
    folder = p.get("folder") or ""
    if not os.path.isabs(folder):
        raise ValueError(f"folder must be an absolute path, not {folder!r}")
    folder = os.path.normpath(folder)
    if os.path.lexists(folder):
        raise ValueError(f"folder must be a new folder, and {folder} exists already. Name a new one.")
    if not os.path.isdir(os.path.dirname(folder)):
        raise ValueError(f"The folder that would hold {os.path.basename(folder)} doesn't exist: "
                         f"{os.path.dirname(folder)}")
    busy = _render_in_progress()
    if busy:
        raise RuntimeError(busy)
    nodes = _render_nodes(batch)
    by_id = dict(nodes)
    node_id = p.get("node") or ""
    if node_id not in by_id:
        raise ValueError(f"The batch has changed since its nodes were listed (no match for {node_id}). "
                         "List them again.")
    n = by_id[node_id]
    if _RENDER_NODE_TYPES[type(n).__name__] != "Write File":
        raise ValueError(f"{node_id} is a Render node; render_frames renders a Write File node. "
                         "Use render_batch_nodes for Render nodes.")
    missing = [a for a in _WRITE_ATTRS if getattr(n, a, None) is None]
    if missing:
        raise ValueError(f"This Write File node has no {', '.join(missing)} in this Flame; nothing was changed.")
    batch_name = _s(batch.name)
    before = {a: _attr_value(n, a) for a in _WRITE_ATTRS}
    bypass_before = {i: bool(_attr_value(x, "bypass")) for i, x in nodes}
    want = {"media_path": folder, "version_number": version, "range_start": start, "range_end": end}

    os.mkdir(folder, _RENDER_FOLDER_MODE)
    job = None
    try:
        os.chmod(folder, _RENDER_FOLDER_MODE)
        _set_attr(n, "media_path", folder)
        _set_attr(n, "version_number", version)
        _set_range(n, start, end)
        differ = _write_differences(n, want)
        if differ:
            raise RuntimeError("Flame did not take the Write File settings (" + "; ".join(differ)
                               + "); nothing was rendered.")
        # Bypass every other Render and Write File node, as render_batch_nodes does
        bypass_want = {i: i != node_id for i, _ in nodes}
        for i, x in nodes:
            if bool(_attr_value(x, "bypass")) != bypass_want[i]:
                x.bypass.set_value(bypass_want[i])
        if {i: bool(_attr_value(x, "bypass")) for i, x in nodes} != bypass_want:
            raise RuntimeError("Flame did not take the Bypass changes; nothing was rendered.")
        resolved = ""
        try:
            resolved = _s(n.get_resolved_media_path())
        except Exception:
            pass   # only reported; the folder is what counts
        job = {"job_id": secrets.token_hex(6), "state": "queued", "batch_group": batch_name,
               "node": node_id, "folder": folder, "resolved_path": resolved, "frames": [start, end],
               "expected": end - start + 1, "version": version, "render_option": option,
               "created": time.time(), "started": None, "finished": None, "error": None,
               "version_after_render": None, "restore_problems": [], "md5": {}}
        with _render_jobs_lock:
            _render_jobs[job["job_id"]] = job
            for old in [k for k, j in _render_jobs.items() if j["state"] not in ("queued", "running")]:
                if len(_render_jobs) <= _RENDER_JOBS_MAX:
                    break
                del _render_jobs[old]

        def run():
            with _render_jobs_lock:
                job.update(state="running", started=time.time())
            error = "the render was interrupted"
            try:
                ok = batch.render(render_option=option)
                error = "Flame's render() returned False" if ok is False else None
            except Exception as exc:
                error = str(exc) or type(exc).__name__
            finally:
                try:
                    after = _s(_attr_value(n, "version_number"))
                except Exception:
                    after = None
                try:
                    problems = _restore_render_state(n, before, nodes, bypass_before)
                except Exception as exc:    # the job must leave "running" whatever happens here
                    problems = [f"restoring the node failed ({exc})"]
                with _render_jobs_lock:
                    job.update(state="failed" if error else "rendered", error=error, finished=time.time(),
                               version_after_render=after, restore_problems=problems)
                entry = {"time": time.strftime("%H:%M:%S"),
                         "action": f"render_frames ({batch_name}, job {job['job_id']}, finished)",
                         "status": "error" if error or problems else "ok",
                         "ms": int((job["finished"] - job["started"]) * 1000)}
                if error or problems:
                    entry["error"] = " ".join([error or ""] + (["Not restored: " + "; ".join(problems)] if problems else [])).strip()
                _action_log.append(entry)
                print(f"[Firestorm] render_frames {batch_name} job {job['job_id']}: {entry['status']} {entry.get('error', '')}")

        # A Foreground render holds Flame's main thread past the request limit
        flame.schedule_idle_event(run)
    except BaseException as exc:
        if job is not None:
            with _render_jobs_lock:
                _render_jobs.pop(job["job_id"], None)
        problems = _restore_render_state(n, before, nodes, bypass_before)
        try:
            os.rmdir(folder)
        except OSError as rm_exc:
            problems.append(f"the new folder {folder} could not be removed ({rm_exc})")
        if problems and isinstance(exc, Exception):
            raise RuntimeError(f"{exc} Putting the node back failed, so it is changed: "
                               + "; ".join(problems)) from None
        raise
    return {"job_id": job["job_id"], "state": "queued", "batch_group": batch_name, "node": node_id,
            "folder": folder, "resolved_path": resolved, "frames": [start, end], "expected": job["expected"],
            "note": "The node's path, version, range and every Bypass are put back when the render "
                    "ends. Ask get_render_job for progress and, once done, the files."}

def _job_files(folder):
    """[(path relative to folder, size, mtime)] of the files in folder and its subfolders,
    leaving out hidden ones and the .clip file Flame writes beside the frames (seen live, 2027.2)."""
    out = []
    for root, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for f in sorted(files):
            if f.startswith(".") or f.endswith(".clip"):
                continue
            path = os.path.join(root, f)
            try:
                st = os.stat(path)
            except OSError:
                continue   # removed while listing
            out.append((os.path.relpath(path, folder), st.st_size, st.st_mtime))
    return out

def _md5(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()

# Answered in the HTTP thread, not on Flame's main thread: get_render_job reads only the
# bridge's memory and the disk, and hashing a sequence there would freeze Flame. An
# action listed here must never touch the flame module.
_HTTP_ACTIONS = frozenset({"get_render_job", "acquire_flame", "release_flame", "hand_over", "get_audit_log"})

@_action("get_render_job", "Report on a render_frames job: state, files written, and when done the files with size and md5")
def _act_get_render_job(p):
    job_id = p.get("job_id") or ""
    with _render_jobs_lock:
        if not job_id:
            return {"jobs": [{k: j[k] for k in ("job_id", "state", "batch_group", "node", "folder", "created")}
                             for j in reversed(list(_render_jobs.values()))]}
        job = _render_jobs.get(job_id)
        if job is None:
            raise ValueError(f"No render job {job_id}. The bridge keeps the last {_RENDER_JOBS_MAX} "
                             "since Flame started.")
        snap = {k: v for k, v in job.items() if k != "md5"}
        cache = dict(job["md5"])
    files = _job_files(snap["folder"]) if os.path.isdir(snap["folder"]) else []
    state, error = snap["state"], snap["error"]
    result = {}
    if state == "rendered":
        # A Foreground render has ended when render() returns. The Background Reactor and
        # Burn are still writing then: done once there is a file per frame
        if len(files) >= snap["expected"] or snap["render_option"] == "Foreground":
            state = "done"
        else:
            state = "running"
        if state == "done" and len(files) != snap["expected"]:
            result["warning"] = (f"{len(files)} files for {snap['expected']} frames: a movie format "
                                 "writes one file, and missing frames write none. Check the files.")
    result = dict(snap, state=state, error=error, files_written=len(files), **result)
    if files and state == "running":
        result["seconds_since_last_file"] = round(time.time() - max(m for _, _, m in files), 1)
    if state == "done":
        budget, listed, new, skipped = _MD5_BUDGET, [], {}, 0
        for rel, size, mtime in files:
            key = f"{rel}|{size}|{mtime}"
            digest = cache.get(key)
            if digest is None and size > _MD5_BUDGET:
                skipped += 1  # would hold this request past the caller's timeout
            elif digest is None and budget >= size:
                try:
                    digest = _md5(os.path.join(snap["folder"], rel))
                    new[key] = digest
                    budget -= size
                except OSError:
                    digest = None
            elif digest is None:
                budget = 0    # keep the files in order: the rest on the next call
            listed.append({"file": rel, "size": size, "md5": digest})
        with _render_jobs_lock:
            job["md5"].update(new)
        result["files"] = listed
        pending = sum(1 for f in listed if f["md5"] is None) - skipped
        if skipped:
            result["md5_skipped"] = skipped
            result["md5_note"] = f"{skipped} files over {_MD5_BUDGET >> 20} MiB are not hashed here."
        if pending:
            result["md5_pending"] = pending
            result["note"] = f"md5 not yet worked out for {pending} files; ask again for them."
    return result

# Switching batch groups. Reported by production users, and the reload from the last save
# seen on 2027.2 (a Python edit is gone after close() then open() unless an iterate saved it): open()
# on a group that is already open but not current doesn't make it current; close() on
# the current group fails; close() on a group that is open but not current reloads it
# from its last save, losing changes since. So the only switch known for an open group
# is close() then open() on it, and a group left open in the background can only be
# brought back that way. switch_batch_group never closes the current group.

def _may_have_unsaved_changes(bg):
    # No call is known (looked for in this bridge, flame_api_guide and the tests) that
    # says whether a batch group has changes since its last save. Until a live check
    # finds one, assume it may: switch_batch_group then needs discard_changes.
    return True

def _iteration_count(batch):
    """How many iterations the group has, or None when Flame doesn't say."""
    try:
        return len(batch.batch_iterations)
    except Exception:
        return None

def _current_batch_name():
    import flame
    batch = getattr(flame, "batch", None)
    return _s(batch.name) if batch is not None and batch.opened else ""

@_action("switch_batch_group", "Make a batch group the current one, refusing where unsaved changes could be lost")
def _act_switch_batch_group(p):
    import flame
    name = p.get("name") or ""
    matches = [bg for bg in _desktop().batch_groups if _s(bg.name) == name]
    if not matches:
        raise ValueError(f"Batch group not found: {name}")
    if len(matches) > 1:
        raise ValueError(f"{len(matches)} batch groups are named '{name}'; rename one first.")
    target = matches[0]
    current = _current_batch_name()
    if current == name:
        return {"current": name, "previous": current, "switched": False, "steps": []}
    discard = p.get("discard_changes") is True
    save_first = p.get("save_first") is True
    steps = []
    # An unknown answer counts as open: closing is the step that can lose changes
    target_open = _attr_value(target, "opened") is not False
    if not discard:
        # Checked before anything is saved, so a refusal changes nothing. save_first covers
        # only the group being left: the TARGET, when open in the background, is closed and
        # reloaded from its last save, so that still needs discard_changes.
        risks = []
        if target_open and _may_have_unsaved_changes(target):
            risks.append(f"'{name}' is open in the background. Bringing it forward means closing "
                         "and opening it, which reloads it from its last save: changes made to it "
                         "since would be lost.")
        if current and not save_first and _may_have_unsaved_changes(flame.batch):
            risks.append(f"'{current}' stays open in the background. Getting back to it later "
                         "means reloading it from its last save, so changes not saved by then "
                         "would be lost.")
        if risks:
            if save_first:
                hint = (f"save_first saves '{current}', the group you leave, and never '{name}'. Pass "
                        f"discard_changes=True as well if the user agrees that '{name}' may be reloaded "
                        "from its last save.")
            else:
                hint = ("Pass save_first=True to save the group you leave as a batch iteration (a "
                        "target open in the background is still reloaded from its last save, so that "
                        "also needs discard_changes=True), or discard_changes=True if the user agrees "
                        "to lose the changes.")
            raise RuntimeError("Nothing was changed. " + " ".join(risks) + " The bridge can't tell "
                               "whether a batch group has unsaved changes. " + hint)
    if save_first and current:
        # Saves the group being left as a new batch iteration. Seen live (Flame 2027.2): neither the
        # API's project commit nor the Save Project shortcut writes an edit made from Python to an open
        # group (Flame only saves what it marks as changed, and a Python attribute edit isn't), while
        # iterate() does, and a group is reloaded from what was last saved. Saves the person's
        # unsaved work in that group too.
        batch = flame.batch
        before = _iteration_count(batch)
        try:
            batch.iterate()
        except Exception as exc:
            raise RuntimeError(f"Nothing was changed: saving '{current}' as a batch iteration first "
                               f"failed ({exc}), so the switch to '{name}' was not made.") from None
        after = _iteration_count(batch)
        if before is None or after != before + 1:
            raise RuntimeError(f"Nothing else was changed: iterating '{current}' did not add an "
                               f"iteration that can be read back (count {before} before, {after} after), "
                               f"so the switch to '{name}' was not made.")
        steps.append("iterate")
    try:
        if target_open:
            target.close()
            steps.append("close")
        target.open()
        steps.append("open")
    except Exception as exc:
        done = f" after {' and '.join(steps)}" if steps else ""   # "save" included
        raise RuntimeError(f"Switching to '{name}' failed{done}: {exc}. The current batch group "
                           f"is now '{_current_batch_name()}'.") from None
    now = _current_batch_name()
    if now != name:
        raise RuntimeError(f"Flame's current batch group is '{now}', not '{name}', after "
                           f"{' and '.join(steps)}.")
    return {"current": now, "previous": current, "switched": True, "steps": steps}

@_action("open_batch_group", "Open/navigate into a batch group")
def _act_open_batch_group(p):
    import flame
    for bg in _desktop().batch_groups:
        if _s(bg.name) == p["name"]:
            bg.open()
            return {"status": "opened", "batch_group": p["name"]}
    raise ValueError(f"Batch group not found: {p['name']}")


# ===========================================================================
# ACTIONS — Batch (open batch context)
# ===========================================================================

def _require_batch():
    import flame
    if not hasattr(flame, "batch") or not flame.batch.opened:
        raise RuntimeError("No batch group is currently open. Use open_batch_group first.")
    return flame.batch

@_action("get_batch_nodes", "List nodes in the open batch group")
def _act_get_batch_nodes(p):
    batch = _require_batch()
    return [{"name": _safe(n, "name"), "type": _safe(n, "type")} for n in batch.nodes]

@_action("get_batch_node_types", "List all available batch node types")
def _act_get_batch_node_types(p):
    batch = _require_batch()
    return sorted(batch.node_types)

@_action("create_batch_node", "Create a node in the open batch group")
def _act_create_batch_node(p):
    batch = _require_batch()
    node = batch.create_node(p["type"])
    if p.get("name") and hasattr(node, "name"):
        node.name = p["name"]
    return {"name": _safe(node, "name"), "type": _safe(node, "type")}

@_action("connect_batch_nodes", "Connect two nodes in the batch")
def _act_connect_batch_nodes(p):
    batch = _require_batch()
    src = batch.get_node(p["source_name"])
    dst = batch.get_node(p["target_name"])
    batch.connect_nodes(src, p["source_output"], dst, p["target_input"])
    return {"status": "connected"}

@_action("disconnect_batch_node", "Disconnect an input on a batch node")
def _act_disconnect_batch_node(p):
    batch = _require_batch()
    node = batch.get_node(p["name"])
    batch.disconnect_node(node, p["input_name"])
    return {"status": "disconnected"}

@_action("get_batch_node_info", "Inspect a batch node's attributes")
def _act_get_batch_node_info(p):
    batch = _require_batch()
    node = batch.get_node(p["name"])
    attrs = [a for a in dir(node) if not a.startswith("__")]
    ins = [_s(s) if not hasattr(s, "name") else _s(s.name) for s in node.input_sockets] if hasattr(node, "input_sockets") else []
    outs = [_s(s) if not hasattr(s, "name") else _s(s.name) for s in node.output_sockets] if hasattr(node, "output_sockets") else []
    return {"name": _safe(node, "name"), "type": _safe(node, "type"),
            "input_sockets": ins, "output_sockets": outs, "attrs": attrs}

@_action("describe_node_type", "Create a node of a type in the open batch, list its attributes, delete it")
def _act_describe_node_type(p):
    # A node type's attributes exist only on a node, not on its class, so the only way
    # to list them is to make one. It is deleted again before returning.
    import flame
    batch = _require_batch()
    node = batch.create_node(p["type"])
    try:
        # node.attributes names them; they are not in dir(node). Some can't be read in
        # the node's current mode (a Timewarp's duration, outside Duration mode).
        attributes = {}
        for a in sorted(_s(n) for n in (getattr(node, "attributes", None) or [])):
            try:
                v = getattr(node, a)
                v = v.get_value() if hasattr(v, "get_value") else v
                attributes[a] = _s(v)[:120]
            except Exception as exc:
                attributes[a] = f"<cannot read: {exc}>"
        ins = [_s(getattr(s, "name", s)) for s in (getattr(node, "input_sockets", None) or [])]
        outs = [_s(getattr(s, "name", s)) for s in (getattr(node, "output_sockets", None) or [])]
        return {"type": p["type"], "class": type(node).__name__, "attributes": attributes,
                "input_sockets": ins, "output_sockets": outs}
    finally:
        flame.delete(node)

# Parking a node: deleting batch nodes from Python was followed by two Flame crashes in
# production (second-hand reports, not reproduced), so park_node takes a node out of the
# graph without deleting it: disconnected, renamed purge_<name>, and moved aside.
_PARK_PREFIX = "purge_"
_PARK_GAP = 300     # schematic units between the other nodes and the parking row
_PARK_STEP = 200    # between parked nodes along the row
_PARK_STEPS = ("disconnect", "rename", "move")

def _find_batch_node(batch, ref):
    """A node of the batch from an id (get_batch_render_nodes) or a unique name."""
    if not ref:    # '' would match any unnamed node (Write File nodes often are)
        raise ValueError("Name the node: a name from get_batch_nodes or an id from get_batch_render_nodes.")
    by_id = dict(_render_nodes(batch))
    if ref in by_id:
        return by_id[ref]
    named = [n for n in batch.nodes or [] if _safe(n, "name") == ref]
    if len(named) == 1:
        return named[0]
    if not named:
        raise ValueError(f"No node '{ref}' in the open batch. Give a name from get_batch_nodes "
                         "or an id from get_batch_render_nodes.")
    raise ValueError(f"{len(named)} nodes are named '{ref}'. For a Render or Write File node give "
                     "its id from get_batch_render_nodes; otherwise rename one of them first.")

def _node_links(node):
    """{"input": {socket: [connected node names]}, "output": {...}}, or None when this Flame
    doesn't answer in that shape. Checked on 2027.2: the entries are bare node names, with
    no socket part, so a name containing a dot is a name like any other."""
    v = getattr(node, "sockets", None)
    v = v.get_value() if hasattr(v, "get_value") else v
    if not isinstance(v, dict):
        return None
    out = {}
    for side in ("input", "output"):
        d = v.get(side)
        if not isinstance(d, dict) or not all(isinstance(c, (list, tuple)) for c in d.values()):
            return None
        out[side] = {_s(k): [_s(e) for e in c] for k, c in d.items()}
    return out

def _feeds(batch, node, name):
    """[(other node, its input socket)] fed by node, or None when connections can't be read."""
    out = []
    for m in batch.nodes or []:
        if m is node:
            continue
        links = _node_links(m)
        if links is None:
            return None
        out += [(m, sock) for sock, conn in links["input"].items() if name in conn]
    return out

def _park_disconnect(batch, node):
    """[step results] for taking every connection off node, inputs then outputs."""
    name = _safe(node, "name")
    links = _node_links(node)
    ins = [_s(getattr(s, "name", s)) for s in (getattr(node, "input_sockets", None) or [])]
    steps = []
    # Inputs: disconnect_node(node, input) is the call disconnect_batch_node makes
    todo = [s for s in ins if links is None or links["input"].get(s)]
    errors = []
    for sock in todo:
        try:
            batch.disconnect_node(node, sock)
        except Exception as exc:
            errors.append(f"{sock}: {exc}")
    after = _node_links(node)
    if errors:
        steps.append({"step": "disconnect_inputs", "status": "failed", "detail": "; ".join(errors)})
    elif after is None:
        steps.append({"step": "disconnect_inputs", "status": "unknown",
                      "detail": f"disconnect_node ran on {', '.join(todo) or 'no inputs'}; this Flame "
                                "doesn't say what is connected, so it was not read back"})
    else:
        left = [s for s, c in after["input"].items() if c]
        steps.append({"step": "disconnect_inputs", "status": "failed" if left else "ok",
                      "detail": f"still connected: {', '.join(left)}" if left else f"{len(todo)} disconnected"})
    # Outputs: each input elsewhere that this node feeds. Needs the connections, and a
    # name only this node has, since connections name nodes
    if [n for n in batch.nodes or [] if _safe(n, "name") == name] != [node]:
        steps.append({"step": "disconnect_outputs", "status": "skipped",
                      "detail": f"another node is also named '{name}', so its connections can't be told apart"})
        return steps
    fed = _feeds(batch, node, name)
    if fed is None:
        steps.append({"step": "disconnect_outputs", "status": "skipped",
                      "detail": "this Flame doesn't say what a node's outputs feed; disconnect them by hand"})
        return steps
    errors = []
    for m, sock in fed:
        try:
            batch.disconnect_node(m, sock)
        except Exception as exc:
            errors.append(f"{_safe(m, 'name')}.{sock}: {exc}")
    left = _feeds(batch, node, name)
    left_txt = ", ".join(f"{_safe(m, 'name')}.{s}" for m, s in left or [])
    ok = not errors and left == []
    steps.append({"step": "disconnect_outputs", "status": "ok" if ok else "failed",
                  "detail": f"{len(fed)} disconnected" if ok else "; ".join(errors + ([f"still fed: {left_txt}"] if left_txt else []))})
    return steps

def _park_rename(batch, node):
    name = _safe(node, "name")
    if name.startswith(_PARK_PREFIX):
        return {"step": "rename", "status": "ok", "detail": f"already '{name}'"}
    taken = {_safe(n, "name") for n in batch.nodes or [] if n is not node}
    new, k = _PARK_PREFIX + name, 2
    while new in taken:
        new, k = f"{_PARK_PREFIX}{name}_{k}", k + 1
    _set_attr(node, "name", new)
    got = _safe(node, "name")
    if got != new:
        return {"step": "rename", "status": "failed", "detail": f"asked '{new}', Flame has '{got}'"}
    return {"step": "rename", "status": "ok", "detail": f"'{name}' is now '{new}'"}

def _pos(n):
    return float(_attr_value(n, "pos_x")), float(_attr_value(n, "pos_y"))

def _park_move(batch, node):
    # The parking row lies past the lowest pos_y of the nodes still in use, starting at
    # their lowest pos_x, one _PARK_STEP further for each node parked there already
    others = [n for n in batch.nodes or [] if n is not node]
    live = [n for n in others if not _safe(n, "name").startswith(_PARK_PREFIX)] or [node]
    parked = len(others) - len([n for n in others if not _safe(n, "name").startswith(_PARK_PREFIX)])
    # Whole numbers: Flame's pos_x/pos_y setters refuse a float (seen live, 2027.2)
    x = int(round(min(_pos(n)[0] for n in live) + _PARK_STEP * parked))
    y = int(round(min(_pos(n)[1] for n in live) - _PARK_GAP))
    _set_attr(node, "pos_x", x)
    _set_attr(node, "pos_y", y)
    got = _pos(node)
    if abs(got[0] - x) > 0.5 or abs(got[1] - y) > 0.5:
        return {"step": "move", "status": "failed", "detail": f"asked ({x:g}, {y:g}), Flame has ({got[0]:g}, {got[1]:g})"}
    return {"step": "move", "status": "ok", "detail": f"moved to ({x:g}, {y:g})"}

@_action("park_node", "Take a batch node out of the graph without deleting it: disconnect, rename purge_<name>, move aside")
def _act_park_node(p):
    batch = _require_batch()
    node = _find_batch_node(batch, p.get("node") or "")
    wanted = p.get("steps") or list(_PARK_STEPS)
    unknown = [s for s in wanted if s not in _PARK_STEPS]
    if unknown:
        raise ValueError(f"steps must be among {', '.join(_PARK_STEPS)}, not {', '.join(map(str, unknown))}")
    # Each step on its own: a failure is reported and the next step still runs, so the
    # result shows exactly what was done. Never flame.delete.
    results = []
    for step, fn in (("disconnect", lambda: _park_disconnect(batch, node)),
                     ("rename", lambda: [_park_rename(batch, node)]),
                     ("move", lambda: [_park_move(batch, node)])):
        if step not in wanted:
            continue
        try:
            results += fn()
        except Exception as exc:
            results.append({"step": step, "status": "failed", "detail": str(exc)})
    ids = [i for i, n in _render_nodes(batch) if n is node]
    out = {"name": _safe(node, "name"), "steps": results,
           "ok": all(r["status"] == "ok" for r in results)}
    if ids:
        out["id"] = ids[0]   # a Render or Write File node's id changes with its position
    return out

# get_graph: the whole batch in one read. Parameters are read only when asked for (by
# name or by a pattern on node.attributes), and the reply is cut at max_chars so a big
# batch can't flood the caller.
_GRAPH_MAX_CHARS = 30000
_GRAPH_MAX_CHARS_LIMIT = 200000
_GRAPH_VALUE_CHARS = 120

def _graph_value(n, attr):
    try:
        return _s(_attr_value(n, attr))[:_GRAPH_VALUE_CHARS]
    except Exception as exc:
        return f"<cannot read: {exc}>"

def _source_socket(sources, src_name, dest_name):
    """The output socket of the node named src_name that dest_name hangs on, or None when
    that isn't one socket (the entries name nodes only, so it is read off the source's own
    output map; two nodes with one name, or one node on two outputs, can't be told)."""
    found = [n for n in sources if _safe(n, "name") == src_name]
    links = _node_links(found[0]) if len(found) == 1 else None
    socks = [k for k, c in links["output"].items() if dest_name in c] if links else []
    return socks[0] if len(socks) == 1 else None

def _graph_node(n, render_ids, names, attributes, pattern, nodes_all=()):
    name = _safe(n, "name")
    entry = {"name": name, "type": _safe(n, "type"), "class": type(n).__name__}
    if id(n) in render_ids:
        entry["id"] = render_ids[id(n)]
    if names.count(name) > 1:
        entry["duplicate_name"] = True
    try:
        entry["pos"] = list(_pos(n))
    except Exception:
        entry["pos"] = None
    bypass = _attr_value(n, "bypass")
    entry["bypass"] = None if bypass is None else bool(bypass)
    entry["colour"] = _node_colour(n)
    entry["colour_label"] = _s(_attr_value(n, "schematic_colour_label") or "")
    entry["input_sockets"] = [_s(getattr(s, "name", s)) for s in (getattr(n, "input_sockets", None) or [])]
    entry["output_sockets"] = [_s(getattr(s, "name", s)) for s in (getattr(n, "output_sockets", None) or [])]
    links = _node_links(n)
    entry["inputs"] = None if links is None else {
        sock: [{"node": e, "socket": _source_socket(nodes_all, e, name)} for e in conn]
        for sock, conn in links["input"].items() if conn}
    if attributes or pattern:
        have = [_s(a) for a in (getattr(n, "attributes", None) or [])]
        chosen = [a for a in have if a in attributes or (pattern and pattern.search(a))]
        entry["params"] = {a: _graph_value(n, a) for a in chosen}
    return entry

@_action("get_graph", "Read the whole open batch (or a named batch group) as nodes, sockets, links, positions and chosen parameters")
def _act_get_graph(p):
    batch = _batch_by_name(p.get("name", ""))
    attributes = p.get("attributes") or []
    if not isinstance(attributes, list) or not all(isinstance(a, str) for a in attributes):
        raise ValueError("attributes must be a list of attribute names")
    try:
        pattern = re.compile(p["filter"]) if p.get("filter") else None
    except re.error as exc:
        raise ValueError(f"filter is not a valid regular expression: {exc}") from None
    limit = p.get("max_chars") or _GRAPH_MAX_CHARS
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1000 <= limit <= _GRAPH_MAX_CHARS_LIMIT:
        raise ValueError(f"max_chars must be a whole number from 1000 to {_GRAPH_MAX_CHARS_LIMIT}")
    nodes_all = list(batch.nodes or [])
    render_ids = {id(n): i for i, n in _render_nodes(batch)}
    names = [_safe(n, "name") for n in nodes_all]
    out, size, truncated = [], 0, False
    for n in nodes_all:
        entry = _graph_node(n, render_ids, names, attributes, pattern, nodes_all)
        size += len(json.dumps(entry, cls=_FlameEncoder))
        if size > limit:
            truncated = True
            break
        out.append(entry)
    links_known = all(e["inputs"] is not None for e in out)
    result = {"batch_group": _s(batch.name), "nodes": out, "node_count": len(nodes_all),
              "returned": len(out), "truncated": truncated, "links_known": links_known}
    if truncated:
        result["note"] = (f"Cut at max_chars={limit}: {len(nodes_all) - len(out)} nodes left out. Ask for "
                          "fewer parameters, or a larger max_chars.")
    if not links_known:
        result["links_note"] = "This Flame doesn't say what some nodes' inputs are connected to (inputs is null)."
    return result

# Node parameters. OFX parameters can't be read or set through Python attributes, so
# get_node_params and set_node_params go through a saved node setup: save_node_setup
# into a private temporary folder, read (and for a set, patch) the .params.xml file,
# load_node_setup it back onto the same node, then save again to read the result back.
#
# EVERY ASSUMPTION ABOUT THE FILE IS IN THIS BLOCK (_params_* below). Checked live on
# 2027.2 for Toggle, Popup, TextField and single-channel Float (read and set); other
# types and layouts are still refused or marked unknown.
# Replace this block when a live check says otherwise.
# - save_node_setup(base) is given a path without extension and writes base.params.xml
#   (and base.openfx_node) for an OFX node; other node types write other files (a
#   native Match Grain writes base.matchGrain_node), which are refused.
# - .params.xml is XML, root <OFXParameters>, one <Parameter Name="<id>" Type="<type>">
#   per parameter, Name written before Type.
# - Toggle, Popup (an index) and TextField hold <value>v</value>, TextField's in CDATA.
# - Float holds <Data><Channel Name="..."><Extrap>constant</Extrap><Value>v</Value>
#   <Uncollapsed/></Channel></Data>; at the plugin's default only <Uncollapsed/> is in the
#   channel (no Value): read back as "default", never as missing.
# - Anything else in a channel (keys of an animated parameter: never seen) is left alone.
# A key that doesn't match exactly one Parameter, a type not listed in _PARAM_TYPES, a
# second channel, or a channel whose content isn't one of the two known layouts is
# refused, and nothing is loaded.
_PARAMS_EXT = ".params.xml"
_PARAM_TYPES = ("Toggle", "Popup", "TextField", "Float")
_PARAM_NAME = re.compile(r"^[A-Za-z0-9_.:-]{1,200}$")
_PARAM_CHANNEL_KNOWN = re.compile(r"^(<Uncollapsed/>|<Extrap>[^<]*</Extrap><Value>[^<]*</Value><Uncollapsed/>)$")
_PARAMS_MAX_CHARS = 20000
_PARAMS_SET_MAX = 50

class _ParamRefused(ValueError):
    pass

def _params_read(text):
    """{name: {"type", "value", ...}} for each Parameter in a .params.xml text. A float at
    its default has value None and "default": True; several channels give "channels"; a
    layout not known gives "unknown": True. A name found twice gets "duplicate": True."""
    import xml.etree.ElementTree as ET
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise RuntimeError(f"The saved setup's {_PARAMS_EXT} is not XML this bridge can read ({exc}).") from None
    out = {}
    for el in root.iter("Parameter"):
        name, kind = el.get("Name") or "", el.get("Type") or ""
        entry = {"type": kind}
        value = el.find("value")
        channels = el.findall("./Data/Channel")
        if value is not None:
            entry["value"] = value.text or ""
        elif channels:
            vals, known = {}, True
            for ch in channels:
                if {c.tag for c in ch} - {"Extrap", "Value", "Uncollapsed"}:
                    known = False
                v = ch.find("Value")
                vals[ch.get("Name") or ""] = None if v is None else (v.text or "")
            if not known:
                entry.update(value=None, unknown=True)
            elif len(vals) == 1:
                entry["value"] = next(iter(vals.values()))
                if entry["value"] is None:
                    entry["default"] = True
            else:
                entry.update(value=None, channels=vals)
        else:
            entry.update(value=None, unknown=True)
        if name in out:
            out[name]["duplicate"] = True
            continue
        out[name] = entry
    return out

def _params_format(kind, value):
    """The text a value is written as, for a parameter of this type."""
    if kind == "Toggle":
        if value in (True, False, 0, 1) and not isinstance(value, float):
            return "1" if value else "0"
        raise _ParamRefused(f"a Toggle takes true/false (or 1/0), not {value!r}")
    if kind == "Popup":
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            return str(value)
        raise _ParamRefused(f"a Popup takes the index of its choice (0, 1, ...), not {value!r}")
    if kind == "TextField":
        if isinstance(value, str) and "]]>" not in value:
            return value
        raise _ParamRefused(f"a TextField takes text without ']]>', not {value!r}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return repr(float(value))
    raise _ParamRefused(f"a Float takes a number, not {value!r}")

def _params_patch(text, name, value):
    """text with parameter `name` set to `value`, changing nothing else, or _ParamRefused."""
    if not isinstance(name, str) or not _PARAM_NAME.match(name):
        raise _ParamRefused("not a parameter name this bridge will look for")
    found = [m.start() for m in re.finditer(re.escape(f'<Parameter Name="{name}"') + r'[\s>]', text)]
    if len(found) != 1:
        raise _ParamRefused(f"found {len(found)} times in the saved setup, not once")
    start = found[0]
    end = text.find("</Parameter>", start)
    if end < 0:
        raise _ParamRefused("its element has no end in the saved setup")
    end += len("</Parameter>")
    seg = text[start:end]
    if seg.count("<Parameter ") != 1:
        raise _ParamRefused("another parameter is nested inside it")
    kind = re.search(r'\sType="([^"]*)"', seg[:seg.find(">") + 1])
    kind = kind.group(1) if kind else ""
    if kind not in _PARAM_TYPES:
        raise _ParamRefused(f"its type '{kind}' is not one this bridge knows how to set "
                            f"({', '.join(_PARAM_TYPES)})")
    new = _params_format(kind, value)
    if kind == "Float":
        if seg.count("<Channel ") != 1 or seg.count("</Channel>") != 1:
            raise _ParamRefused("it has more than one channel (or none); only single-channel Floats are set")
        open_end = seg.find(">", seg.find("<Channel ")) + 1
        close = seg.find("</Channel>")
        inner = seg[open_end:close]
        if not _PARAM_CHANNEL_KNOWN.match(inner):
            raise _ParamRefused("its channel holds something other than one plain value (animated?)")
        if inner == "<Uncollapsed/>":   # at its default: no value stored yet
            inner = f"<Extrap>constant</Extrap><Value>{new}</Value><Uncollapsed/>"
        else:
            inner = re.sub(r"<Value>[^<]*</Value>", f"<Value>{new}</Value>", inner)
        seg = seg[:open_end] + inner + seg[close:]
    else:
        if seg.count("<value>") != 1 or seg.count("</value>") != 1:
            raise _ParamRefused("it doesn't hold exactly one <value>")
        a, b = seg.find("<value>") + len("<value>"), seg.find("</value>")
        seg = seg[:a] + (f"<![CDATA[{new}]]>" if kind == "TextField" else new) + seg[b:]
    return text[:start] + seg + text[end:]

def _params_same(kind, asked, got):
    """True if the value read back is the one asked for."""
    try:
        if kind == "Float":
            return abs(float(got) - float(asked)) <= 1e-6 * max(1.0, abs(float(asked)))
        return got == _params_format(kind, asked)
    except (TypeError, ValueError):
        return False

def _private_dir():
    import tempfile
    path = tempfile.mkdtemp(prefix="firestorm-params-")
    os.chmod(path, 0o700)   # mkdtemp's mode already; said again since Flame runs with umask 0
    return path

def _remove_dir(path):
    """Remove a temporary folder; a message if that failed, else None."""
    import shutil
    try:
        shutil.rmtree(path)
        return None
    except OSError as exc:
        msg = f"The temporary folder {path} could not be removed ({exc})."
        print(f"[Firestorm] {msg}")
        return msg

def _save_params(node, folder, stem):
    """The .params.xml text of node's setup, saved into folder."""
    base = os.path.join(folder, stem)
    try:
        ok = node.save_node_setup(base)
    except Exception as exc:
        raise RuntimeError(f"Flame could not save the node's setup: {exc}") from None
    path = base + _PARAMS_EXT
    if not os.path.isfile(path):
        wrote = sorted(f[len(stem):] for f in os.listdir(folder) if f.startswith(stem))
        raise RuntimeError(
            f"The node's saved setup has no {_PARAMS_EXT} (save_node_setup returned {ok!r}; it "
            f"wrote {', '.join(wrote) or 'nothing'}). Only OFX nodes' parameters can be read this way.")
    with open(path, "rb") as f:
        return f.read().decode("utf-8")

def _node_state(node):
    """What a setup load must not change: name, position, connections."""
    try:
        pos = list(_pos(node))
    except Exception:
        pos = None
    return {"name": _safe(node, "name"), "pos": pos, "links": _node_links(node)}

def _params_filter(p):
    try:
        return re.compile(p["filter"]) if p.get("filter") else None
    except re.error as exc:
        raise ValueError(f"filter is not a valid regular expression: {exc}") from None

@_action("get_node_params", "Read a node's parameters (OFX ones too) from its saved setup, only those matching a filter")
def _act_get_node_params(p):
    batch = _require_batch()
    node = _find_batch_node(batch, p.get("node") or "")
    pattern = _params_filter(p)
    limit = p.get("max_chars") or _PARAMS_MAX_CHARS
    if not isinstance(limit, int) or isinstance(limit, bool) or not 500 <= limit <= _GRAPH_MAX_CHARS_LIMIT:
        raise ValueError(f"max_chars must be a whole number from 500 to {_GRAPH_MAX_CHARS_LIMIT}")
    folder = _private_dir()
    try:
        params = _params_read(_save_params(node, folder, "node"))
    finally:
        problem = _remove_dir(folder)
    chosen = {k: v for k, v in params.items() if not pattern or pattern.search(k)}
    out, size, truncated = {}, 0, False
    for k, v in chosen.items():
        size += len(k) + len(json.dumps(v))
        if size > limit:
            truncated = True
            break
        out[k] = v
    result = {"node": _safe(node, "name"), "params": out, "count": len(params), "matched": len(chosen),
              "returned": len(out), "truncated": truncated}
    if problem:
        result["cleanup_problem"] = problem
    return result

@_action("set_node_params", "Set a node's parameters (OFX ones too) by patching its saved setup and loading it back, read back per key")
def _act_set_node_params(p):
    batch = _require_batch()
    node = _find_batch_node(batch, p.get("node") or "")
    wanted = p.get("params")
    if not isinstance(wanted, dict) or not wanted:
        raise ValueError("params must be an object of {parameter name: value}, with at least one entry")
    if len(wanted) > _PARAMS_SET_MAX:
        raise ValueError(f"At most {_PARAMS_SET_MAX} parameters per call.")
    folder = _private_dir()
    try:
        before_state = _node_state(node)
        text = _save_params(node, folder, "node")
        before = _params_read(text)
        refused = []
        for k, v in wanted.items():
            try:
                text = _params_patch(text, k, v)
            except _ParamRefused as exc:
                refused.append(f"{k}: {exc}")
        if refused:
            raise ValueError("Nothing was changed: " + "; ".join(refused) + ".")
        base = os.path.join(folder, "node")
        with open(base + _PARAMS_EXT, "wb") as f:
            f.write(text.encode("utf-8"))
        load_error = None
        try:
            if node.load_node_setup(base) is False:
                load_error = "load_node_setup returned False"
        except Exception as exc:
            load_error = str(exc) or type(exc).__name__
        # Never taken on Flame's word: save again and compare
        readback_error = None
        try:
            after = _params_read(_save_params(node, folder, "readback"))
        except Exception as exc:
            after, readback_error = {}, str(exc)
        after_state = _node_state(node)
    finally:
        problem = _remove_dir(folder)
    report, ok = {}, load_error is None and readback_error is None
    for k, v in wanted.items():
        kind = before.get(k, {}).get("type", "")
        got = after.get(k, {})
        entry = {"requested": v, "before": before.get(k, {}).get("value"), "after": got.get("value")}
        if readback_error:
            entry["status"] = "unknown"
        elif got.get("default"):
            # A value equal to the plugin's default is stored without a value: right if
            # the default was asked for, which the file can't say
            entry["status"] = "default"
            entry["note"] = "Flame stores it as the plugin's default; right only if that is what you asked for."
        elif _params_same(kind, v, got.get("value")):
            entry["status"] = "ok"
        else:
            entry["status"] = "failed"
            ok = False
        report[k] = entry
    others = [] if readback_error else sorted(k for k in before if k not in wanted and after.get(k) != before[k])
    changed = [f for f in ("name", "pos", "links") if before_state[f] != after_state[f]]
    result = {"node": after_state["name"], "loaded": load_error is None, "params": report,
              "other_params_changed": others[:20], "node_changed": changed,
              "ok": ok and not changed and all(e["status"] == "ok" for e in report.values())}
    if readback_error:
        result["readback_error"] = (f"{readback_error} The setup was loaded{'' if load_error is None else ' (with an error)'}, "
                                    "but what the node holds now could not be read back.")
    if load_error:
        result["load_error"] = load_error
        result["warning"] = ("Loading the setup failed. The node may be in a half-state (Flame has been "
                             "seen rendering a node's old state after a failed load). Check it with a "
                             "render, or load the setup onto a fresh node.")
    if changed:
        result["node_changed_detail"] = {f: {"before": before_state[f], "after": after_state[f]} for f in changed}
    if problem:
        result["cleanup_problem"] = problem
    return result

@_action("get_batch_reels", "List reels in the open batch")
def _act_get_batch_reels(p):
    batch = _require_batch()
    return [{"name": _s(r.name)} for r in batch.reels]

@_action("get_batch_shelf_reels", "List shelf reels in the open batch")
def _act_get_batch_shelf_reels(p):
    batch = _require_batch()
    return [{"name": _s(r.name)} for r in batch.shelf_reels]

@_action("batch_select_nodes", "Select nodes by name in the batch")
def _act_batch_select_nodes(p):
    batch = _require_batch()
    nodes = [batch.get_node(n) for n in p["names"]]
    batch.select_nodes(nodes)
    return {"selected": len(nodes)}

@_action("batch_organize", "Auto-layout nodes in the batch")
def _act_batch_organize(p):
    batch = _require_batch()
    batch.organize()
    return {"status": "organized"}

@_action("batch_frame_all", "Frame all nodes in the batch viewport")
def _act_batch_frame_all(p):
    batch = _require_batch()
    batch.frame_all()
    return {"status": "framed"}

@_action("load_batch_setup", "Load a batch setup from file")
def _act_load_batch_setup(p):
    batch = _require_batch()
    batch.load_setup(p["path"])
    return {"status": "loaded", "path": p["path"]}

@_action("save_batch_setup", "Save the current batch setup to file")
def _act_save_batch_setup(p):
    batch = _require_batch()
    batch.save_setup(p["path"])
    return {"status": "saved", "path": p["path"]}

@_action("batch_import_clip", "Import a clip into the open batch")
def _act_batch_import_clip(p):
    batch = _require_batch()
    reel = p.get("reel") or _s(batch.reels[0].name)
    clip = batch.import_clip(p["path"], reel)
    return {"name": _s(clip.name) if clip else "unknown", "reel": reel}

@_action("get_batch_iterations", "List batch iterations")
def _act_get_batch_iterations(p):
    batch = _require_batch()
    return [{"name": _safe(bi, "name")} for bi in batch.batch_iterations]

@_action("save_batch_iteration", "Save the current batch iteration")
def _act_save_batch_iteration(p):
    batch = _require_batch()
    batch.save_current_iteration()
    return {"status": "saved"}

@_action("batch_iterate", "Create a new batch iteration")
def _act_batch_iterate(p):
    batch = _require_batch()
    # iterate() acts on the current group, whichever that is
    group = p.get("group") or ""
    if group and _s(batch.name) != group:
        raise ValueError(f"The current batch group is '{_s(batch.name)}', not '{group}'; nothing "
                         "was iterated. Make it current with switch_batch_group first.")
    batch.iterate()
    return {"status": "iterated", "batch_group": _s(batch.name)} if group else {"status": "iterated"}

@_action("set_batch_viewport_layout", "Set the batch viewport layout")
def _act_set_batch_viewport_layout(p):
    batch = _require_batch()
    batch.set_viewport_layout(p["layout"])
    return {"status": "set", "layout": p["layout"]}


# ===========================================================================
# ACTIONS — Timeline
# ===========================================================================

@_action("get_timeline_info", "Get info about the current timeline")
def _act_get_timeline_info(p):
    import flame
    tl = flame.timeline
    result = {"type": _safe(tl, "type")}
    if hasattr(tl, "clip") and tl.clip:
        result["clip_name"] = _safe(tl.clip, "name")
    return result

@_action("get_current_segment", "Get info about the current timeline segment")
def _act_get_current_segment(p):
    import flame
    seg = flame.timeline.current_segment
    if seg is None:
        return {"segment": None}
    return {"name": _safe(seg, "name"), "type": type(seg).__name__}


# ===========================================================================
# ACTIONS — MediaHub
# ===========================================================================

@_action("get_mediahub_files_path", "Get the MediaHub files browser path")
def _act_get_mediahub_files_path(p):
    import flame
    return {"path": _s(flame.mediahub.files.get_path())}

@_action("set_mediahub_files_path", "Set the MediaHub files browser path")
def _act_set_mediahub_files_path(p):
    import flame
    flame.mediahub.files.set_path(p["path"])
    # set_path can report success without the browser moving, so read it back
    now = _s(flame.mediahub.files.get_path())
    if now.rstrip("/") != p["path"].rstrip("/"):
        raise RuntimeError(f"Flame did not change the MediaHub files path (it is {now!r})")
    return {"path": now}

@_action("get_mediahub_archives_path", "Get the MediaHub archives path")
def _act_get_mediahub_archives_path(p):
    import flame
    return {"path": _s(flame.mediahub.archives.get_path())}

@_action("set_mediahub_archives_path", "Set the MediaHub archives path")
def _act_set_mediahub_archives_path(p):
    import flame
    flame.mediahub.archives.set_path(p["path"])
    # set_path can report success without the browser moving, so read it back
    now = _s(flame.mediahub.archives.get_path())
    if now.rstrip("/") != p["path"].rstrip("/"):
        raise RuntimeError(f"Flame did not change the MediaHub archives path (it is {now!r})")
    return {"path": now}


# ===========================================================================
# ACTIONS — Messages / Console
# ===========================================================================

@_action("show_console_message", "Show a message in Flame's console")
def _act_show_console_message(p):
    import flame
    flame.messages.show_in_console(
        p["message"],
        p.get("type", "info"),
        p.get("duration", 3),
    )
    return {"status": "shown"}

@_action("show_dialog_message", "Show a dialog message in Flame")
def _act_show_dialog_message(p):
    import flame
    title = str(p.get("title", "MCP"))
    message = str(p["message"])
    flame.messages.show_in_dialog(title, message, "info", ["Ok"])
    return {"status": "shown"}

@_action("clear_console", "Clear Flame's console")
def _act_clear_console(p):
    import flame
    flame.messages.clear_console()
    return {"status": "cleared"}


# ===========================================================================
# ACTIONS — Navigation / UI
# ===========================================================================

@_action("go_to", "Navigate Flame UI to a named tab (e.g. 'MediaHub', 'Timeline', 'Batch')")
def _act_go_to(p):
    import flame
    flame.go_to(str(p["target"]))
    return {"status": "navigated", "target": p["target"]}

@_action("execute_command", "Run a shell command on the Flame workstation")
def _act_execute_command(p):
    import flame
    exit_code, stdout, stderr = flame.execute_command(
        p["command"], blocking=True, shell=True,
        capture_stdout=True, capture_stderr=True)
    return {"exit_code": exit_code, "stdout": stdout, "stderr": stderr}

@_action("execute_shortcut", "Trigger a Flame keyboard shortcut")
def _act_execute_shortcut(p):
    import flame
    flame.execute_shortcut(p["shortcut"])
    return {"status": "executed"}

@_action("get_current_tab", "Get the currently active Flame tab")
def _act_get_current_tab(p):
    import flame
    return {"tab": _s(flame.get_current_tab())}

@_action("set_current_tab", "Switch Flame to a specific tab")
def _act_set_current_tab(p):
    import flame
    flame.set_current_tab(p["tab"])
    return {"tab": p["tab"]}

@_action("get_media_panel_selection", "Get selected entries in the media panel")
def _act_get_media_panel_selection(p):
    import flame
    entries = flame.media_panel.selected_entries
    out = []
    for e in (entries or []):
        entry = {"name": _safe(e, "name"), "type": type(e).__name__}
        node = _wiretap_node(e)
        if node:
            entry["node"] = node
        out.append(entry)
    return out


# ===========================================================================
# ACTIONS — User
# ===========================================================================

@_action("get_current_user", "Get the current Flame user")
def _act_get_current_user(p):
    import flame
    user = flame.users.current_user
    return {"name": _safe(user, "name")}


# ===========================================================================
# ACTIONS — Assistant skills
# ===========================================================================
# Claude Code's skills are folders holding a SKILL.md, in ~/.claude/skills. A site
# can share skills between users and workstations with a shared folder, named by
# "skills_folder" in firestorm_config.json: every skill in it is linked into each
# user's ~/.claude/skills (sync_skills, run when the bridge starts and from the
# dashboard's Refresh), and share_skill moves one of a user's own skills into it.
# Claude Code follows the links and notices new skills without a restart. Only
# files are touched, never the Flame project.

SKILLS_DIR = os.path.join(os.path.expanduser("~"), ".claude", "skills")
SKILLS_BACKUP_DIR = os.path.join(CONFIG_DIR, "skills_backup")
# Skills that come with the user's Anthropic account, which Claude Code keeps in
# synced/<account>/ with a .bucket-<account> marker beside each
_ACCOUNT_SKILLS_DIR = os.path.join(SKILLS_DIR, "synced")
_SKILL_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
# A skill is about Flame if its SKILL.md says so or uses Firestorm's tools. The
# dashboard shows only these and the shared skills.
_FLAME_SKILL = re.compile(r"\b(flame|firestorm|logik|wiretap|autodesk)\b|mcp__firestorm", re.IGNORECASE)


def _shared_skills_folder() -> str:
    path = str(_site_config().get("skills_folder") or "").strip()
    return os.path.expanduser(path) if path else ""


def _skill_meta(folder) -> dict:
    """name and description from the front matter of folder/SKILL.md, and whether it is about Flame."""
    meta = {}
    try:
        with open(os.path.join(folder, "SKILL.md"), encoding="utf-8", errors="replace") as f:
            text = f.read(32768)
    except OSError:
        return meta
    if text.startswith("---"):
        end = text.find("\n---", 3)
        key = None
        for line in text[3:end if end > 0 else len(text)].splitlines():
            m = re.match(r"^([A-Za-z_-]+):\s*(.*)$", line)
            if m:
                key, val = m.group(1), m.group(2).strip()
                meta[key] = "" if val in (">", "|", ">-", "|-") else val
            elif key and line[:1] in (" ", "\t"):
                meta[key] = (meta[key] + " " + line.strip()).strip()
    for k in ("name", "description"):
        v = meta.get(k, "")
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        meta[k] = v
    return {"name": meta["name"], "description": meta["description"], "flame": bool(_FLAME_SKILL.search(text))}


def _skill_dirs(root) -> dict:
    """{folder name: path} of the skills directly inside root."""
    out = {}
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return out
    for n in names:
        path = os.path.join(root, n)
        if not n.startswith(".") and os.path.isfile(os.path.join(path, "SKILL.md")):
            out[n] = path
    return out


def _account_skills() -> dict:
    """The current account's skills: the synced folder whose marker is newest."""
    best, best_time = None, -1.0
    try:
        for n in os.listdir(_ACCOUNT_SKILLS_DIR):
            if n.startswith(".bucket-"):
                folder = os.path.join(_ACCOUNT_SKILLS_DIR, n[len(".bucket-"):])
                t = os.path.getmtime(os.path.join(_ACCOUNT_SKILLS_DIR, n))
                if os.path.isdir(folder) and t > best_time:
                    best, best_time = folder, t
    except OSError:
        pass
    return _skill_dirs(best) if best else {}


def _links_to(link, target) -> bool:
    return os.path.islink(link) and os.path.realpath(link) == os.path.realpath(target)


def sync_skills() -> dict:
    """Link every shared skill into ~/.claude/skills and remove links to shared
    skills that have gone. A user's own skill of the same name is left alone."""
    done = {"linked": [], "removed": [], "conflicts": []}
    shared = _shared_skills_folder()
    if not shared or not os.path.isdir(shared):
        return done
    os.makedirs(SKILLS_DIR, exist_ok=True)
    shared_real = os.path.realpath(shared)
    for n, path in _skill_dirs(shared).items():
        mine = os.path.join(SKILLS_DIR, n)
        if _links_to(mine, path):
            continue
        if os.path.islink(mine) and not os.path.exists(mine):
            os.remove(mine)                   # a broken link: replace it
        elif os.path.lexists(mine):
            done["conflicts"].append(n)
            continue
        os.symlink(path, mine)
        done["linked"].append(n)
    for n in sorted(os.listdir(SKILLS_DIR)):
        mine = os.path.join(SKILLS_DIR, n)
        if os.path.islink(mine) and not os.path.exists(mine):
            target = os.path.join(SKILLS_DIR, os.readlink(mine))
            if os.path.realpath(os.path.dirname(target)) == shared_real:
                os.remove(mine)
                done["removed"].append(n)
    return done


def _copy_skill(src, dest):
    """Copy a skill folder's files only: file flags and ACLs don't survive network volumes."""
    import shutil
    os.makedirs(dest)
    for root, dirs, files in os.walk(src):
        rel = os.path.relpath(root, src)
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for d in dirs:
            os.makedirs(os.path.join(dest, rel, d), exist_ok=True)
        for f in files:
            if f == ".DS_Store":
                continue
            out = os.path.join(dest, rel, f)
            shutil.copyfile(os.path.join(root, f), out)
            if os.access(os.path.join(root, f), os.X_OK):
                os.chmod(out, 0o777)
            else:
                os.chmod(out, 0o666)


@_action("get_skills", "List the assistant skills this user has (Claude Code, ~/.claude/skills) and the site's shared skills; flame marks those about Flame")
def _act_get_skills(p):
    shared = _shared_skills_folder()
    shared_skills = _skill_dirs(shared) if shared else {}
    skills = []
    for n, path in _skill_dirs(SKILLS_DIR).items():
        entry = {"folder": n, **_skill_meta(path)}
        if n in shared_skills and _links_to(path, shared_skills[n]):
            entry.update(source="shared", linked=True)
        else:
            entry.update(source="personal", linked=False, conflict=n in shared_skills)
        skills.append(entry)
    seen = {s["folder"] for s in skills}
    for n, path in shared_skills.items():
        if n not in seen:
            skills.append({"folder": n, **_skill_meta(path), "source": "shared", "linked": False})
    for n, path in _account_skills().items():
        skills.append({"folder": n, **_skill_meta(path), "source": "account", "linked": False})
    for s in skills:
        s["name"] = s["name"] or s["folder"]
    return {
        "skills": skills,
        "skills_dir": SKILLS_DIR,
        "shared_folder": shared,
        "shared_folder_ok": bool(shared) and os.path.isdir(shared),
    }


@_action("sync_skills", "Link the site's shared skills into this user's ~/.claude/skills")
def _act_sync_skills(p):
    if not _shared_skills_folder():
        raise ValueError("No shared skills folder: set skills_folder in firestorm_config.json")
    return sync_skills()


@_action("share_skill", "Move one of this user's skills into the site's shared skills folder, leaving a link in its place")
def _act_share_skill(p):
    import shutil
    name = str(p.get("name") or "")
    if not _SKILL_NAME.match(name):
        raise ValueError(f"Not a skill folder name: {name!r}")
    shared = _shared_skills_folder()
    if not shared:
        raise ValueError("No shared skills folder: set skills_folder in firestorm_config.json")
    mine = os.path.join(SKILLS_DIR, name)
    if os.path.islink(mine) or not os.path.isfile(os.path.join(mine, "SKILL.md")):
        raise ValueError(f"{name} is not one of your own skills in {SKILLS_DIR}")
    dest = os.path.join(shared, name)
    if os.path.lexists(dest):
        raise ValueError(f"The shared folder already has a skill named {name}")
    os.makedirs(shared, exist_ok=True)
    try:
        _copy_skill(mine, dest)
    except Exception:
        shutil.rmtree(dest, ignore_errors=True)
        raise
    # Keep the original, then put a link to the shared copy in its place
    os.makedirs(SKILLS_BACKUP_DIR, exist_ok=True)
    backup = os.path.join(SKILLS_BACKUP_DIR, name + "-" + time.strftime("%Y%m%d-%H%M%S"))
    shutil.move(mine, backup)
    os.symlink(dest, mine)
    return {"shared": dest, "backup": backup}


# ===========================================================================
# Frames and thumbnails
# ===========================================================================
# Frames are read straight from the framestore with Flame's own command-line
# tools, so this runs on the HTTP thread, not Flame's main thread. Only finding a
# clip's Wiretap node needs the Flame API. Reading never changes the project, so
# it is allowed while read-only is on.

_READ_FRAME = os.environ.get("FIRESTORM_READ_FRAME", "/opt/Autodesk/io/bin/read_frame")
_WIRETAP_TOOLS = os.environ.get("FIRESTORM_WIRETAP_TOOLS", "/opt/Autodesk/wiretap/tools/current")
THUMB_DIR = os.path.join(_cache_dir(), "thumbs")
_THUMB_CACHE_MAX = 3000
_WIRETAP_LOCK = threading.Lock()                # one Wiretap tool at a time
_NODE_RE = re.compile(r"^/projects/[A-Za-z0-9_./-]+$")


def _wiretap_node(obj):
    """A clip's Wiretap node id, or None for anything without one."""
    try:
        node = _s(obj.get_wiretap_node_id())
    except Exception:
        return None
    return node if node and node != "None" else None


def _run_wiretap(args, timeout):
    """Run one Wiretap tool. Two at once lock each other out ("Locked by
    IfffsWiretapServ"), and so can Flame itself, so calls take turns and a lock is
    retried a few times."""
    for attempt in range(4):
        with _WIRETAP_LOCK:
            out = subprocess.run(args, capture_output=True, timeout=timeout)
        text = (out.stderr or b"").decode(errors="replace") + (out.stdout or b"").decode(errors="replace")[:300]
        if "Locked by" not in text or attempt == 3:
            return out
        time.sleep(0.3 * (attempt + 1))


def _wiretap(tool, node, timeout=15):
    out = _run_wiretap([os.path.join(_WIRETAP_TOOLS, tool), "-n", node], timeout)
    if out.returncode != 0:
        raise RuntimeError(f"{tool}: {(out.stderr or out.stdout).decode(errors='replace').strip()[:300]}")
    return out.stdout.decode(errors="replace")


def _png(width, height, rgb):
    """Encode 8-bit RGB rows as a PNG with the standard library."""
    stride = width * 3
    raw = b"".join(b"\x00" + rgb[y * stride:(y + 1) * stride] for y in range(height))
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 6))
            + chunk(b"IEND", b""))


_THUMB_RECHECK = 600     # seconds before a cached frame is checked against its clip again


def _prune_thumbs():
    try:
        files = [os.path.join(THUMB_DIR, f) for f in os.listdir(THUMB_DIR) if f.endswith(".png")]
        if len(files) <= _THUMB_CACHE_MAX:
            return
        files.sort(key=lambda f: os.path.getmtime(f))
        for f in files[:len(files) - _THUMB_CACHE_MAX]:
            for path in (f, f[:-4] + ".json"):
                if os.path.exists(path):
                    os.remove(path)
    except OSError:
        pass


def _clip_layout(node):
    """The clip's format text and frame count. The count comes from the Duration
    timecode in the format text when it is there, which saves starting a second
    Wiretap tool (about a second each)."""
    fmt_text = _wiretap("wiretap_get_clip_format", node)
    m = re.search(r"<Duration>(\d+):(\d+):(\d+)[:;+](\d+)</Duration>", fmt_text)
    rate = re.search(r"^FrameRate ([\d.]+)", fmt_text, re.M)
    if m and rate and float(rate.group(1)) > 0:
        h, mi, sec, fr = (int(x) for x in m.groups())
        frames = ((h * 60 + mi) * 60 + sec) * round(float(rate.group(1))) + fr
        if frames > 0:
            return fmt_text, frames
    return fmt_text, int(_wiretap("wiretap_get_num_frames", node).split()[0])


def _read_frame(node, frame, width, height):
    # No -O: read_frame's default order already starts at the top row. -O turns it upside down.
    out = _run_wiretap([_READ_FRAME, "-n", node, "-W", str(width), "-H", str(height),
                        "-i", str(frame)], 60)
    # read_frame aborts on exit (status 134) even after writing a whole frame,
    # so judge it by the size of what it wrote
    size = width * height * 3
    if len(out.stdout) < size:
        raise RuntimeError("read_frame returned no image: "
                           + out.stderr.decode(errors="replace").strip()[:300])
    rgb = out.stdout[:size]
    return rgb, rgb.count(0) == size


def clip_frame_png(node, frame=None, width=320):
    """One frame of a clip as PNG bytes, plus what was read.

    frame is a 0-based index into the clip; None or negative means the middle frame,
    or the first frame if the middle one is black. The height follows from the
    clip's aspect. Unrendered timeline effects read as black, so `blank` says when
    every pixel is zero.

    Frames are cached in THUMB_DIR. A cached frame is served as is for
    _THUMB_RECHECK seconds, then checked against the clip's format text, which
    carries its modification time."""
    if not _NODE_RE.match(node or "") or ".." in node:
        raise ValueError("Not a clip node id")
    if not os.path.isfile(_READ_FRAME):
        raise RuntimeError(f"Flame's read_frame tool is not at {_READ_FRAME}")
    auto = frame is None or int(frame) < 0
    width = max(16, min(int(width), 3840))
    # "v2": frames cached before the orientation fix were upside down
    key = hashlib.sha256(f"v2|{node}|{'auto' if auto else int(frame)}|{width}".encode()).hexdigest()[:32]
    png_path = os.path.join(THUMB_DIR, key + ".png")
    meta_path = os.path.join(THUMB_DIR, key + ".json")

    meta = None
    try:
        with open(meta_path) as f:
            meta = json.load(f)
        if time.time() - os.path.getmtime(meta_path) < _THUMB_RECHECK:
            with open(png_path, "rb") as f:
                return f.read(), dict(meta["info"], cached=True)
    except (OSError, ValueError, KeyError):
        meta = None

    fmt_text, frames = _clip_layout(node)
    fmt_hash = hashlib.sha256(fmt_text.encode()).hexdigest()
    if meta and meta.get("fmt") == fmt_hash:
        try:
            with open(png_path, "rb") as f:
                png = f.read()
            os.utime(meta_path)
            return png, dict(meta["info"], cached=True)
        except OSError:
            pass

    fmt = dict(line.split(" ", 1) for line in fmt_text.splitlines() if " " in line)
    src_w, src_h = int(fmt["Width"]), int(fmt["Height"])
    try:
        pixel_ratio = float(fmt.get("PixelRatio") or 1) or 1.0
    except ValueError:
        pixel_ratio = 1.0
    if frames <= 0:
        raise ValueError("The clip has no frames")
    frame = frames // 2 if auto else min(int(frame), frames - 1)
    height = max(1, round(width * src_h / (src_w * pixel_ratio)))

    rgb, blank = _read_frame(node, frame, width, height)
    if auto and blank and frame != 0:
        first, first_blank = _read_frame(node, 0, width, height)
        if not first_blank:
            rgb, blank, frame = first, False, 0

    info = {"frame": frame, "frames": frames, "width": width, "height": height,
            "source_width": src_w, "source_height": src_h, "blank": blank}
    png = _png(width, height, rgb)
    try:
        _make_folders(THUMB_DIR)
        for path, data in ((png_path, png),
                           (meta_path, json.dumps({"fmt": fmt_hash, "info": info}).encode())):
            tmp = f"{path}.{threading.get_ident()}.tmp"
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, path)
        _prune_thumbs()
    except OSError:
        pass
    return png, dict(info, cached=False)


# ===========================================================================
# ACTIONS — Lease: one agent at a time changes Flame
# ===========================================================================

# Protection against honest mistakes between well-behaved agents, not security: a caller
# names itself (the X-Firestorm-Agent header, which the MCP server sends) and declares
# its own class. With no lease held every call works as it does without one. While a
# lease is held, mutating calls from anyone but its holder (callers with no name too)
# are refused in do_POST, before the work queue; reads are never gated. Each call by the
# holder renews the lease; one not renewed for its ttl expires. A priority agent asking
# for a standard agent's lease boots it at its next natural break point: when the
# holder has no call running or queued and no render of the bridge's has a render()
# still to return. Nothing is ever stopped or cancelled. The state is in memory only.
# Lock order: _lease_cond may be held while taking _work_lock or _render_jobs_lock,
# never the other way round.
_AGENT_HEADER = "X-Firestorm-Agent"
_AGENT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@:-]{0,63}$")
_USER = "user"                # the holder while the lease is handed over to the person
_LEASE_TTL = 600              # seconds a lease lasts without a call from its holder
_HAND_OVER_TTL = 7200
_LEASE_TTL_MAX = 86400
_MAX_WAIT = 300               # how long an acquire waits for Flame, by default
_MAX_WAIT_LIMIT = 3600
_ACQUIRE_POLL = 20            # one acquire request waits this long, then answers "waiting"
_WAITER_STALE = 60            # a waiter that hasn't asked again for this long has given up
_OUTCOME_KEEP = 90            # how long the end of a wait is kept to tell the asker
_BOOTED_KEEP = 3600           # how long a booted agent is told who took Flame
_HOLD_LIMIT = _DISPATCH_TIMEOUT - 20   # a held call waits at most this, leaving time to run
_CONTEXT_TIMEOUT = 60         # for recording or restoring an agent's batch group
_LEASE_ACTIONS = frozenset({"acquire_flame", "release_flame", "hand_over"})
_lease_cond = threading.Condition()
_lease = None     # the lease held now, or None
_waiters = []     # acquires waiting for Flame, in the order they asked
_booted = {}      # agent -> who took Flame from it, why and when
_outcomes = {}    # agent -> (time, why its wait ended), for its next acquire
_contexts = {}    # agent -> {"project", "batch_group"} it works in (restore_context)
_audit_log = deque(maxlen=500)   # lease events and mutating calls only
_request = threading.local()     # .agent: the caller of the request this thread serves

def _lease_log(event, agent, status="ok", **detail):
    entry = {"time": time.strftime("%H:%M:%S"), "action": f"lease: {event}", "status": status,
             "agent": agent, "ms": 0}
    entry.update({k: v for k, v in detail.items() if v is not None})
    _action_log.append(entry)
    _audit_log.append(entry)

_SECRET_ARG = re.compile(r"token|password|secret|credential", re.IGNORECASE)
_BULK_ARGS = ("code", "content", "contents", "data", "text", "body")

def _short(v, n=80):
    if isinstance(v, (bool, int, float)) or v is None:
        return v
    if isinstance(v, (list, tuple)):
        return [_short(x, 40) for x in v[:5]] + ([f"... {len(v)} in all"] if len(v) > 5 else [])
    if isinstance(v, dict):
        return {str(k)[:40]: _short(x, 40) for k, x in list(v.items())[:10]}
    s = str(v)
    return s if len(s) <= n else s[:n] + "..."

def _log_args(action, params):
    """The arguments of a mutating call, for the audit log: secrets and file contents left
    out, run_python's code as its length and first line, everything cut short."""
    if not isinstance(params, dict):
        return None
    out = {}
    for k, v in list(params.items())[:20]:
        if _SECRET_ARG.search(str(k)):
            out[k] = "<left out>"
        elif k in _BULK_ARGS and isinstance(v, str):
            first = v.strip().splitlines()[0] if v.strip() else ""
            out[k] = f"<{len(v)} chars> {_short(first, 80)}" if action == "run_python" and k == "code" else f"<{len(v)} chars>"
        else:
            out[k] = _short(v)
    return out

def _render_busy():
    """The bridge's render whose render() has not returned yet, or None. A Background
    Reactor job may still be writing files after that: Flame itself is free by then."""
    with _render_jobs_lock:
        jobs = [j["job_id"] for j in _render_jobs.values() if j["state"] in ("queued", "running")]
        if jobs:
            return f"render job {jobs[0]}"
        if _batch_renders_pending:
            return "a render_batch_nodes render"
    return None

def _holder_busy(agent):
    """What the holder still has going (a call running or queued, a render), or None at a
    natural break point."""
    with _work_lock:
        if _running and _running.get("agent") == agent:
            return f"its call '{_running['action']}', running for {time.time() - _running['started']:.0f} s"
        queued = [i["action"] for i in _work_queue if i["state"] == "queued" and i.get("agent") == agent]
    if queued:
        return f"its call '{queued[0]}', queued"
    return _render_busy()

def _best_waiter():
    """Priority (and hand-over) waiters first, then in the order they asked."""
    return min(_waiters, key=lambda w: (w["klass"] != "priority", w["asked"]), default=None)

def _pending_boot():
    """The priority waiter about to boot the standard holder, or None."""
    w = _best_waiter()
    if _lease and _lease["klass"] == "standard" and w and w["klass"] == "priority":
        return w
    return None

def _lease_grant(w, now, returns_to=None):
    global _lease
    _waiters.remove(w)
    holder = _USER if w["hand_over"] else w["agent"]
    _lease = {"holder": holder, "klass": "user" if w["hand_over"] else w["klass"],
              "purpose": w["purpose"], "ttl": w["ttl"], "since": now, "expires": now + w["ttl"],
              "granted_to": w["agent"], "restore_context": w["restore_context"] and not w["hand_over"],
              "restore_due": w["restore_context"] and not w["hand_over"],
              "strict": w["strict"], "save_first": w["save_first"], "discard_changes": w["discard_changes"],
              "returns_to": returns_to}
    _booted.pop(holder, None)
    _lease_log("hand over" if w["hand_over"] else "acquire", holder, purpose=w["purpose"],
               klass=_lease["klass"], by=w["agent"] if w["hand_over"] else None)
    _lease_cond.notify_all()

def _lease_end(old, now, event, **detail):
    """Take the lease from its holder (released or expired). A lease taken in a boot whose
    asker chose queued_calls="hold" goes back to the agent it was taken from."""
    global _lease
    _lease = None
    _lease_log(event, old["holder"], purpose=old["purpose"], **detail)
    back = old.get("returns_to")
    if back:
        _lease = dict(back, since=now, expires=now + back["ttl"], returns_to=None)
        _booted.pop(back["holder"], None)
        _lease_log("returned", back["holder"], purpose=back["purpose"], by=old["holder"])
    _lease_cond.notify_all()

def _drop_waiters(now, timed_out):
    """Drop the waiters whose asker stopped asking or, with timed_out, whose max_wait passed."""
    for w in list(_waiters):
        if timed_out and now >= w["deadline"]:
            why = (f"waited {w['max_wait']:.0f} s (max_wait) for Flame, which was still held by "
                   f"'{_lease['holder'] if _lease else '?'}'"
                   + (f", waiting on {w['waiting_on']}" if w.get("waiting_on") else "") + ".")
            event = "acquire timed out"
        elif not timed_out and now - w["seen"] > _WAITER_STALE:
            why, event = f"stopped asking for more than {_WAITER_STALE} s, so the wait was given up.", "acquire given up"
        else:
            continue
        _waiters.remove(w)
        _outcomes[w["agent"]] = (now, why)
        _lease_log(event, w["agent"], status="error", error=why, purpose=w["purpose"])

def _lease_tick(now):
    """Bring the lease up to date: expiries, waits that ended, grants and boots. Called
    with _lease_cond held, by every request that looks at the lease."""
    global _lease
    if _lease and now >= _lease["expires"]:
        _lease_end(_lease, now, "expired")
    for agent in [a for a, (t, _) in _outcomes.items() if now - t > _OUTCOME_KEEP]:
        del _outcomes[agent]
    for agent in [a for a, b in _booted.items() if now - b["at"] > _BOOTED_KEEP]:
        del _booted[agent]
    _drop_waiters(now, timed_out=False)
    w = _best_waiter()
    if w is not None and _lease is None:
        _lease_grant(w, now)
    elif w is not None and _pending_boot() is w:
        w["waiting_on"] = _holder_busy(_lease["holder"])
        if w["waiting_on"] is None:
            old = _lease
            _booted[old["holder"]] = {"by": w["agent"], "purpose": w["purpose"], "at": now,
                                      "queued_calls": w["queued_calls"]}
            _lease_log("boot", old["holder"], by=w["agent"], purpose=w["purpose"],
                       queued_calls=w["queued_calls"])
            _lease = None
            _lease_grant(w, now, returns_to=old if w["queued_calls"] == "hold" else None)
    elif w is not None:
        w["waiting_on"] = (f"the lease of '{_lease['holder']}' ({_lease['klass']}), until it is released "
                           f"or expires in {_lease['expires'] - now:.0f} s")
    # Last, so a wait with max_wait 0 still gets a lease that is free now
    _drop_waiters(now, timed_out=True)

def _who(lease, now):
    who = "the user (handed over)" if lease["holder"] == _USER else f"'{lease['holder']}' ({lease['klass']})"
    return f"{who} for '{lease['purpose']}', {max(0, lease['expires'] - now):.0f} s left"

def _lease_refusal(agent, action, now, booted=None, pending=None):
    if pending:
        msg = (f"'{pending['agent']}' (priority) is taking Flame for '{pending['purpose']}' once your "
               f"running work ends, so '{action}' was not run.")
    elif booted:
        msg = (f"Flame was taken from you by '{booted['by']}' for '{booted['purpose']}' at "
               f"{time.strftime('%H:%M:%S', time.localtime(booted['at']))}, so '{action}' was not run.")
        if _lease:
            msg += f" It is leased to {_who(_lease, now)}."
    else:
        msg = f"'{action}' was not run: Flame is leased to {_who(_lease, now)}."
    msg += " Nothing in Flame was changed."
    if not agent:
        msg += " This call carries no agent name: pass agent='<your name>' on every Firestorm call."
    return msg + " Wait for the lease to end (flame_status shows it), or call acquire_flame."

def _lease_gate(agent, action, mutating, hold_until):
    """None if the call may go on, else why not. A call from the holder renews its lease.
    A call from an agent booted with queued_calls="hold" waits (until hold_until) for the
    lease to be free or back with it."""
    with _lease_cond:
        while True:
            now = time.time()
            _lease_tick(now)
            hold = False
            if _lease and agent and agent == _lease["holder"]:
                _lease["expires"] = now + _lease["ttl"]
                pending = _pending_boot() if mutating else None
                if not pending:
                    return None
                if pending["queued_calls"] != "hold":
                    return _lease_refusal(agent, action, now, pending=pending)
                hold = True
            elif not mutating or _lease is None:
                return None
            else:
                booted = _booted.get(agent) if agent else None
                if not (booted and booted["queued_calls"] == "hold"):
                    return _lease_refusal(agent, action, now, booted=booted)
                hold = True
            if hold and now >= hold_until:
                return (f"'{action}' was held for {_HOLD_LIMIT:.0f} s waiting for the lease to come back "
                        f"and it didn't (leased to {_who(_lease, now) if _lease else 'nobody'}), so it was "
                        "not run and will not run later. Nothing in Flame was changed.")
            _lease_cond.wait(min(1.0, max(0.01, hold_until - now)))

def _lease_allows_queued(agent):
    """For the drain: may a mutating call already queued still run? Not if the lease went
    to someone else after it was let in."""
    with _lease_cond:
        lease = _lease
        if lease is None or time.time() >= lease["expires"] or lease["holder"] == agent:
            return None
        return _lease_refusal(agent, "this call", time.time())

def _lease_status():
    """The lease for /status: holder, class, purpose, time left, any pending boot and what
    it waits on, and who else waits. None while nobody holds or waits."""
    with _lease_cond:
        now = time.time()
        _lease_tick(now)
        if _lease is None and not _waiters:
            return None
        out = {"holder": None}
        if _lease:
            out = {"holder": _lease["holder"], "class": _lease["klass"], "purpose": _lease["purpose"],
                   "seconds_left": round(_lease["expires"] - now), "since": round(now - _lease["since"])}
            if _lease["holder"] == _USER:
                out["handed_over_by"] = _lease["granted_to"]
            if _lease.get("returns_to"):
                out["returns_to"] = _lease["returns_to"]["holder"]
        boot = _pending_boot()
        if boot:
            out["pending_boot"] = {"by": boot["agent"], "purpose": boot["purpose"],
                                   "hand_over": boot["hand_over"],
                                   "waiting_on": boot.get("waiting_on") or "its next check",
                                   "seconds_left": round(boot["deadline"] - now),
                                   "queued_calls": boot["queued_calls"]}
        others = [w for w in _waiters if w is not boot]
        if others:
            out["waiting"] = [{"agent": w["agent"], "class": w["klass"], "purpose": w["purpose"],
                               "seconds_left": round(w["deadline"] - now)} for w in others]
        return out

def _busy_reason():
    """What keeps Flame busy for the bridge: the action running and any render whose
    render() hasn't returned. A modal dialog can't be told: while one is up nothing in the
    bridge answers at all."""
    reasons = []
    with _work_lock:
        if _running:
            reasons.append(f"running '{_running['action']}' for {time.time() - _running['started']:.0f} s"
                           + (f" for '{_running['agent']}'" if _running.get("agent") else ""))
    render = _render_busy()
    if render:
        reasons.append(render)
    return "; ".join(reasons) or None

def _on_main_thread(fn, agent, timeout):
    """Run fn on Flame's main thread through the work queue; (value, error, still_running).
    An item that had not started is abandoned and never runs; one that has started carries on."""
    item = {"action": "lease: context", "params": {}, "fn": fn, "event": threading.Event(),
            "log": False, "client": None, "agent": agent, "state": "queued",
            "deadline": time.time() + timeout}
    with _work_lock:
        _work_queue.append(item)
    item["event"].wait(timeout=timeout)
    with _work_lock:
        if item["state"] == "queued":
            item["state"] = "abandoned"
        state = item["state"]
    if state == "running":
        return None, f"Flame was still working on it after {timeout} s; how it ended is not known yet", True
    if state != "done":
        return None, f"Flame was busy for {timeout} s; nothing was done", False
    return item.get("value"), item.get("error"), False

def _note_context(agent):
    """Main thread, after a mutating call: keep the context of a holder that asked for it."""
    with _lease_cond:
        keep = bool(_lease and _lease["holder"] == agent and _lease["restore_context"])
    if keep:
        try:
            _record_context(agent)
        except Exception as exc:   # never fails the call it follows; said in Flame's shell
            print(f"[Firestorm] Could not note the batch group of '{agent}': {exc}")

def _record_context(agent):
    """Main thread: note the project and batch group this agent works in."""
    import flame
    _contexts[agent] = {"project": _s(flame.projects.current_project.name),
                        "batch_group": _current_batch_name()}

def _restore_context(agent):
    """Main thread: bring back the batch group this agent last worked in. Never switches
    projects, and discards changes only as the agent allowed (switch_batch_group refuses
    where it could lose some: save_first for the group left, discard_changes for a
    target that is open in the background)."""
    import flame
    project = _s(flame.projects.current_project.name)
    current = _current_batch_name()
    saved = _contexts.get(agent)
    if not saved or not saved["batch_group"] or saved["batch_group"] == current:
        _record_context(agent)
        return {"restored": None, "batch_group": current, "note": "nothing to restore"}
    want = saved["batch_group"]
    out = {"asked": want, "batch_group": current, "project": project}
    if saved["project"] != project:
        out.update(restored=False, error=f"The context was recorded in project '{saved['project']}' and "
                   f"project '{project}' is open. The bridge never switches projects.")
    elif read_only():
        out.update(restored=False, error="Read-only is on, so the batch group was not switched.")
    else:
        try:
            with _lease_cond:
                held = _lease if _lease and _lease["holder"] == agent else {}
                save_first, discard = bool(held.get("save_first")), bool(held.get("discard_changes"))
            _act_switch_batch_group({"name": want, "save_first": save_first, "discard_changes": discard})
            out.update(restored=True, batch_group=_current_batch_name())
        except Exception as exc:
            out.update(restored=False, error=str(exc), batch_group=_current_batch_name())
    if out["restored"]:
        _record_context(agent)   # a failed restore keeps the group asked for, to try again
    _lease_log("restore context", agent, status="ok" if out["restored"] else "error",
               error=out.get("error"), **{"from": current, "to": want})
    return out

def _int_arg(p, key, default, low, high):
    v = p.get(key, default)
    if v is None:
        v = default
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not low <= v <= high:
        raise ValueError(f"{key} must be a number from {low} to {high}, not {v!r}")
    return float(v)

def _lease_ask(p, agent, hand_over):
    """acquire_flame and hand_over: wait (up to _ACQUIRE_POLL per request) for the lease."""
    if not agent or not _AGENT_NAME.match(agent) or agent == _USER:
        raise ValueError(f"agent must be a name (letters, digits, . _ @ : -, up to 64) other than "
                         f"'{_USER}', not {agent!r}")
    klass = "priority" if hand_over else (p.get("klass") or "standard")
    if klass not in ("standard", "priority"):
        raise ValueError(f"klass must be 'standard' or 'priority', not {klass!r}")
    purpose = str(p.get("purpose") or "").strip()[:200]
    if not purpose:
        raise ValueError("purpose must say what Flame is wanted for")
    ttl = _int_arg(p, "ttl", _HAND_OVER_TTL if hand_over else _LEASE_TTL, 10, _LEASE_TTL_MAX)
    max_wait = _int_arg(p, "max_wait", _MAX_WAIT, 0, _MAX_WAIT_LIMIT)
    queued = p.get("queued_calls") or "reject"
    if queued not in ("reject", "hold"):
        raise ValueError(f"queued_calls must be 'reject' or 'hold', not {queued!r}")
    wait = p.get("wait", True) is not False
    target = _USER if hand_over else agent
    with _lease_cond:
        now = time.time()
        _lease_tick(now)
        if _lease and _lease["holder"] == agent:
            if hand_over:   # the holder hands its own lease to the user at once
                _lease_log("hand over", _USER, purpose=purpose, by=agent)
                _lease.update(holder=_USER, klass="user", purpose=purpose, ttl=ttl, since=now,
                              expires=now + ttl, granted_to=agent, restore_context=False, restore_due=False)
                _booted.pop(_USER, None)
                _lease_cond.notify_all()
                return {"state": "granted", "lease": _lease_snapshot(_lease, now)}, False
            _lease.update(expires=now + _lease["ttl"])
            # A tick may have made the grant while no request was waiting (after a "waiting"
            # reply); the restore it asked for is still owed, once
            return {"state": "granted", "already_held": True, "lease": _lease_snapshot(_lease, now)}, _take_restore_due()
        mine = next((w for w in _waiters if w["agent"] == agent), None)
        if mine is None:
            outcome = _outcomes.pop(agent, None)
            if outcome:
                raise _LeaseRefused(f"Not granted: {outcome[1]} Nothing was changed.")
            mine = {"agent": agent, "klass": klass, "purpose": purpose, "ttl": ttl, "asked": now,
                    "seen": now, "deadline": now + max_wait, "max_wait": max_wait, "queued_calls": queued,
                    "restore_context": p.get("restore_context") is True, "strict": p.get("strict_context") is True,
                    "save_first": p.get("save_first") is True,
                    "discard_changes": p.get("discard_changes") is True,
                    "hand_over": hand_over}
            _waiters.append(mine)
        mine["seen"] = now
        end = now + _ACQUIRE_POLL
        first = True
        while True:
            _lease_tick(now)
            if _lease and _lease["holder"] == target and _lease["granted_to"] == agent and _lease["since"] >= mine["asked"]:
                return {"state": "granted", "lease": _lease_snapshot(_lease, now)}, _take_restore_due()
            if mine not in _waiters:
                outcome = _outcomes.pop(agent, (now, "the wait ended."))
                raise _LeaseRefused(f"Not granted: {outcome[1]} Nothing was changed.")
            if first and not wait:
                _waiters.remove(mine)
                _lease_cond.notify_all()
                raise _LeaseRefused(f"Not granted, and wait is false: Flame is leased to {_who(_lease, now)}"
                                   + (f", waiting on {mine['waiting_on']}" if mine.get("waiting_on") else "")
                                   + ". Nothing was changed.")
            first = False
            if now >= end:
                mine["seen"] = now
                return {"state": "waiting", "waiting_on": mine.get("waiting_on"),
                        "seconds_left": round(mine["deadline"] - now),
                        "lease": _lease_snapshot(_lease, now) if _lease else None,
                        "note": "Still waiting. Ask again (acquire_flame does) to keep the place; a wait not "
                                f"asked about for {_WAITER_STALE} s is given up."}, False
            _lease_cond.wait(0.25)
            now = time.time()

def _take_restore_due():
    """With _lease_cond held: whether the holder's restore_context restore is still owed,
    and from now on not. (restore_context itself stays, for recording the group.)"""
    due = bool(_lease.get("restore_due"))
    _lease["restore_due"] = False
    return due

def _lease_snapshot(lease, now):
    return {"holder": lease["holder"], "class": lease["klass"], "purpose": lease["purpose"],
            "seconds_left": round(lease["expires"] - now)}

def _lease_context_step(agent):
    """After a grant with restore_context: restore or record the agent's batch group on
    the main thread. A failure with strict_context gives the lease up again."""
    value, error, running = _on_main_thread(lambda p: _restore_context(agent), agent, _CONTEXT_TIMEOUT)
    if running:
        # Still switching: not a failure, so strict_context keeps the lease; check the group
        return {"restored": None, "in_progress": True, "error": error}
    result = value or {"restored": False, "error": error}
    if error and value is None:
        result["error"] = error
    if result.get("restored") is False:
        with _lease_cond:
            if _lease and _lease["holder"] == agent and _lease.get("strict"):
                _lease_end(_lease, time.time(), "release", error="context not restored (strict_context)")
                result["lease_given_up"] = True
    return result

@_action("acquire_flame", "Take the lease on Flame for an agent (standard or priority), waiting for it if held")
def _act_acquire_flame(p):
    out, restore = _lease_ask(p, str(p.get("agent") or "").strip(), hand_over=False)
    if restore:
        out["context"] = _lease_context_step(p["agent"].strip())
        if out["context"].get("lease_given_up"):
            raise RuntimeError("The lease was granted and given up again: strict_context was asked for and "
                               f"the batch group could not be restored ({out['context'].get('error')}).")
    return out

@_action("hand_over", "Hand Flame over to the user: take the lease (booting a standard holder at its break point), then it belongs to 'user'")
def _act_hand_over(p):
    agent = getattr(_request, "agent", None)
    if not agent:
        raise ValueError("hand_over needs a named caller: call acquire_flame first, or set FIRESTORM_AGENT.")
    return _lease_ask(p, agent, hand_over=True)[0]

@_action("release_flame", "Give the lease back (or stop waiting for it)")
def _act_release_flame(p):
    caller = getattr(_request, "agent", None)
    agent = str(p.get("agent") or caller or "").strip()
    if not agent:
        raise ValueError("Name the agent whose lease to release.")
    with _lease_cond:
        now = time.time()
        _lease_tick(now)
        if _lease and _lease["holder"] == agent:
            # The person at the dashboard ("user") may end any lease; an agent only its own
            if agent != _USER and caller and caller != agent and caller != _USER:
                raise ValueError(f"'{caller}' can't release the lease of '{agent}'. Nothing was changed.")
            _lease_end(_lease, now, "release", by=caller if caller and caller != agent else None)
            return {"released": True, "lease": _lease_snapshot(_lease, now) if _lease else None}
        mine = next((w for w in _waiters if w["agent"] == agent), None)
        if mine:
            _waiters.remove(mine)
            _lease_log("acquire withdrawn", agent, purpose=mine["purpose"])
            _lease_cond.notify_all()
            return {"released": False, "withdrawn": True}
        return {"released": False, "note": f"'{agent}' holds no lease and waits for none.",
                "lease": _lease_snapshot(_lease, now) if _lease else None}

@_action("get_audit_log", "Lease events and mutating calls, with the caller and key arguments")
def _act_get_audit_log(p):
    agent = p.get("agent") or ""
    limit = int(_int_arg(p, "limit", 100, 1, _audit_log.maxlen))
    entries = [e for e in list(_audit_log) if not agent or e.get("agent") == agent]
    return {"entries": entries[-limit:], "kept": _audit_log.maxlen}


# ===========================================================================
# HTTP server
# ===========================================================================

# Dashboard and tools reference, served from the web/ folder beside this file
_WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
_WEB_PAGES = {"/": "dashboard.html", "/docs": "docs.html"}
_WEB_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
}


class _ReuseAddrHTTPServer(ThreadingHTTPServer):
    # Threaded so a slow frame read doesn't hold up other requests. Actions are
    # still run one at a time, on Flame's main thread, through _work_queue.
    allow_reuse_address = True
    daemon_threads = True
    # While Flame holds Python nothing accepts, so connections wait in the listen queue.
    # Python's default of 5 filled after a few probes (two connections each), and a busy
    # Flame then looked down. The OS caps it (somaxconn).
    request_queue_size = 128


class _Handler(BaseHTTPRequestHandler):
    remote = False   # True on the TLS listener for other machines (_RemoteHandler)
    _body_read = False

    def _host_ok(self) -> bool:
        """True if the request was addressed to this bridge by one of its own names:
        localhost on the local listener, the machine's names and addresses (and the
        site's remote.hostnames) on the remote one."""
        host = (self.headers.get("Host") or "").strip().lower()
        if self.remote:
            return host in _remote_hosts
        return host in (f"127.0.0.1:{BRIDGE_PORT}", f"localhost:{BRIDGE_PORT}")

    def _token_ok(self) -> bool:
        header = self.headers.get("Authorization") or ""
        scheme, _, given = header.partition(" ")
        expected = _remote_token if self.remote else _token
        if scheme.lower() != "bearer" or not expected:
            return False
        return hmac.compare_digest(given.strip().encode("utf-8"), expected.encode("utf-8"))

    def _client(self):
        """The client's address, for the action log; None for local requests."""
        return self.client_address[0] if self.remote else None

    def _agent(self):
        """The caller's name from the X-Firestorm-Agent header, or None. Raises ValueError
        for a malformed one."""
        name = (self.headers.get(_AGENT_HEADER) or "").strip()
        if name and not _AGENT_NAME.match(name):
            raise ValueError(f"The {_AGENT_HEADER} header must be a name (letters, digits, . _ @ : -, "
                             "up to 64 characters). Nothing was run.")
        return name or None

    def _run_here(self, action, params, log, agent=None):
        """Run one of _HTTP_ACTIONS in this request's thread, logged as the drain logs."""
        entry = {"time": time.strftime("%H:%M:%S"), "action": action}
        if self._client():
            entry["client"] = self._client()
        if agent:
            entry["agent"] = agent
        t0 = time.time()
        _request.agent = agent
        try:
            value = _dispatch(action, params)
        except Exception as exc:
            if log:
                _action_log.append(dict(entry, status="error", error=str(exc), ms=int((time.time() - t0) * 1000)))
            # A lease refusal's message is the whole story: no bridge frames or paths
            self._respond(500, {"ok": False, "error": str(exc),
                                "traceback": "" if isinstance(exc, _LeaseRefused) else traceback.format_exc()})
            return
        if log:
            _action_log.append(dict(entry, status="ok", ms=int((time.time() - t0) * 1000)))
        self._respond(200, {"ok": True, "result": value})

    def _require_token(self) -> bool:
        if self._token_ok():
            return True
        self._respond(401, {"ok": False, "error": "Missing or invalid bridge token"})
        return False

    def do_OPTIONS(self):
        # No cross-origin access: refusing the preflight makes browsers block the call
        self._respond(403, {"ok": False, "error": "Cross-origin requests are not allowed"})

    def do_GET(self):
        if not self._host_ok():
            self._respond(403, {"ok": False, "error": "Forbidden host"})
            return
        if self.path == "/status":
            out = {"ok": True, "bridge": "firestorm_bridge", "port": self.server.server_port,
                   "build": BUILD_ID, "read_only": read_only()}
            lease = _lease_status()
            if self._token_ok():
                # Who holds Flame, why (an agent's own words: shot or client names) and what
                # runs for whom: for token holders only
                out.update(lease=lease, busy_reason=_busy_reason())
            else:
                out["leased"] = lease is not None
            self._respond(200, dict(out, **_main_thread_status()))
        elif self.path in ("/actions", "/log") and not self._require_token():
            return
        elif urlsplit(self.path).path == "/thumb":
            if self._require_token():
                self._serve_thumb()
        elif self.path == "/actions":
            catalog = {name: fn._action_doc for name, fn in sorted(_ACTIONS.items())}
            self._respond(200, {"ok": True, "actions": catalog, "count": len(catalog)})
        elif self.path == "/log":
            self._respond(200, {"ok": True, "log": list(_action_log)})
        elif self.path in _WEB_PAGES:
            self._serve_web(_WEB_PAGES[self.path])
        elif self.path.startswith("/static/"):
            self._serve_web(self.path[len("/static/"):].split("?")[0])
        else:
            self._respond(404, {"ok": False, "error": "Not found"})

    def do_POST(self):
        if not self._host_ok():
            self._respond(403, {"ok": False, "error": "Forbidden host"})
            return
        if self.path not in ("/execute", "/read_only"):
            self._respond(404, {"ok": False, "error": "Not found"})
            return
        if not self._require_token():
            return
        started = time.time()
        try:
            length = int(self.headers.get("Content-Length", 0))
            self._body_read = True
            body = json.loads(self.rfile.read(length))
            if self.path == "/read_only":
                enabled = bool(body.get("enabled"))
                if self.remote and not enabled and not _remote_read_only_off:
                    self._respond(403, {"ok": False, "error": (
                        "Read-only can only be switched off on the workstation running Flame, "
                        "unless the site config sets remote.allow_read_only_off.")})
                    return
                set_read_only(enabled)
                self._respond(200, {"ok": True, "read_only": read_only()})
                return
            action = body.get("action", "")
            params = body.get("params", {})
            try:
                agent = self._agent()
            except ValueError as exc:
                self._respond(400, {"ok": False, "error": str(exc)})
                return
            mutating = action in _ACTIONS and action not in _READ_ACTIONS

            if mutating and read_only():
                entry = {"time": time.strftime("%H:%M:%S"), "action": action,
                         "status": "error", "error": "blocked: read-only", "ms": 0}
                if self._client():
                    entry["client"] = self._client()
                if agent:
                    entry["agent"] = agent
                _action_log.append(entry)
                self._respond(403, {"ok": False, "error": (
                    f"'{action}' was not run: the Firestorm bridge is read-only. Nothing in Flame "
                    "was changed. Read-only is switched off by the user, from the Logik Firestorm "
                    "menu or the dashboard header.")})
                return

            # The lease: checked here, before the work queue, so a refused call changes nothing
            if action in _ACTIONS:
                refusal = _lease_gate(agent, action, mutating, started + _HOLD_LIMIT)
                if refusal:
                    entry = {"time": time.strftime("%H:%M:%S"), "action": action, "status": "error",
                             "error": "blocked: lease", "ms": 0, "args": _log_args(action, params)}
                    if self._client():
                        entry["client"] = self._client()
                    if agent:
                        entry["agent"] = agent
                    _action_log.append(entry)
                    _audit_log.append(entry)
                    self._respond(409, {"ok": False, "error": refusal, "lease": _lease_status()})
                    return

            if action in _HTTP_ACTIONS:
                self._run_here(action, params, body.get("log", True) is not False, agent)
                return

            # A call held for the lease has used some of its time already
            item = {"action": action, "params": params, "event": threading.Event(),
                    "log": body.get("log", True) is not False, "client": self._client(),
                    "agent": agent, "mutating": mutating,
                    "state": "queued", "deadline": started + _DISPATCH_TIMEOUT}
            with _work_lock:
                _work_queue.append(item)
            item["event"].wait(timeout=max(0.0, item["deadline"] - time.time()))
            with _work_lock:
                # Giving up marks the item so the drain skips it when Flame comes back
                if item["state"] == "queued":
                    item["state"] = "abandoned"
                state = item["state"]

            if state in ("abandoned", "expired"):
                self._respond(500, {"ok": False, "error": (
                    f"Timeout waiting for Flame main thread: Flame was busy for "
                    f"{_DISPATCH_TIMEOUT:.0f} s, so '{action}' was not run and will not run later.")})
                return
            if state == "running":
                self._respond(500, {"ok": False, "error": (
                    f"Timeout waiting for Flame main thread: '{action}' is still running after "
                    f"{_DISPATCH_TIMEOUT:.0f} s. It will finish; the action log shows the result.")})
                return

            if "error" in item:
                self._respond(500, {"ok": False, "error": item["error"],
                                    "traceback": item.get("traceback", "")})
            else:
                self._respond(200, {"ok": True, "result": item["value"]})

        except Exception as exc:
            self._respond(500, {"ok": False, "error": str(exc),
                                "traceback": traceback.format_exc()})

    def _respond(self, code, data):
        body = json.dumps(data, cls=_FlameEncoder).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _serve_thumb(self):
        """GET /thumb?node=<wiretap node id>[&frame=<0-based index>][&w=<width>]"""
        q = parse_qs(urlsplit(self.path).query)
        try:
            frame = int(q["frame"][0]) if "frame" in q else None
            width = int(q["w"][0]) if "w" in q else 320
            png, info = clip_frame_png((q.get("node") or [""])[0], frame, width)
        except ValueError as exc:
            self._respond(400, {"ok": False, "error": str(exc)})
            return
        except Exception as exc:
            self._respond(500, {"ok": False, "error": str(exc)})
            return
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(png)))
        self.send_header("Cache-Control", "private, max-age=3600")
        self.send_header("X-Frame-Info", json.dumps(info))
        self.end_headers()
        self.wfile.write(png)

    def _serve_web(self, name):
        """Serve one file from web/. Only bare file names are accepted, so no
        request can reach outside that folder."""
        path = os.path.join(_WEB_DIR, name)
        content_type = _WEB_TYPES.get(os.path.splitext(name)[1])
        if os.path.basename(name) != name or not content_type or not os.path.isfile(path):
            self._respond(404, {"ok": False, "error": "Not found"})
            return
        # Read on every request so an edited page shows up on reload
        with open(path, "rb") as f:
            body = f.read()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        pass


# ---------------------------------------------------------------------------
# Remote access: the TLS listener for other machines
# ---------------------------------------------------------------------------

class _RemoteHTTPServer(_ReuseAddrHTTPServer):

    def __init__(self, address, networks, context):
        self.networks = networks
        self.context = context
        self.refused = set()   # addresses already reported as refused
        if ":" in address[0]:
            self.address_family = socket.AF_INET6
        super().__init__(address, _RemoteHandler)

    def verify_request(self, request, client_address):
        # Runs in the accept loop, before anything is read: an address outside
        # remote.allow_from is dropped without a TLS handshake or a reply
        allowed = _address_allowed(client_address[0], self.networks)
        if not allowed and client_address[0] not in self.refused:
            # Once per address, so a misconfigured client is easy to spot without flooding
            # Flame's shell (a stale name in /etc/hosts was the first one met)
            self.refused.add(client_address[0])
            print(f"[Firestorm] Remote access: refused {client_address[0]} (not in remote.allow_from)")
        return allowed

    def handle_error(self, request, client_address):
        # Failed handshakes, timeouts and port scans are routine on a network; only
        # anything else is worth a traceback in Flame's shell
        import sys
        if not isinstance(sys.exc_info()[1], OSError):
            super().handle_error(request, client_address)


class _RemoteHandler(_Handler):
    remote = True

    def setup(self):
        # The TLS handshake runs here, in this connection's own thread and with a time
        # limit. In the accept loop one stalled client would hold up every other one.
        self.request.settimeout(_REMOTE_TIMEOUT)
        self.request = self.server.context.wrap_socket(self.request, server_side=True)
        super().setup()   # the TLS socket keeps the time limit, so reads have it too

    def _respond(self, code, data):
        # A refusal sent before the body was read (401, 403, 404) still reads it: closing
        # a TLS connection with unread data resets it, and the client loses the answer
        if not self._body_read:
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            if 0 < length <= 1 << 20:
                self.rfile.read(length)
            self._body_read = True
        super()._respond(code, data)

    def finish(self):
        try:
            super().finish()
        finally:
            # The server closes only the plain socket it accepted, which TLS took over
            self.request.close()


def _address_allowed(address: str, networks) -> bool:
    try:
        ip = ipaddress.ip_address(address.split("%")[0])
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return any(ip.version == n.version and ip in n for n in networks)


# A machine name in remote.allow_from, as opposed to an address or a network
_HOST_NAME_RE = re.compile(r"^(?=.*[a-zA-Z])[a-zA-Z0-9]([a-zA-Z0-9.-]*[a-zA-Z0-9])?$")


def _allow_networks(entries):
    """(networks, descriptions) for remote.allow_from. An entry is an address, a network
    (CIDR) or a machine name; a name is looked up now, once, so a machine whose address
    changes later (DHCP) needs a Flame restart. A name that can't be looked up is left out
    with a warning, which only ever allows less; a malformed address or network is an error."""
    networks, allowed = [], []
    for entry in entries:
        if not _HOST_NAME_RE.match(entry):
            network = ipaddress.ip_network(entry, strict=False)   # ValueError: not started
            networks.append(network)
            allowed.append(str(network))
            continue
        try:
            found = sorted({info[4][0].split("%")[0] for info in socket.getaddrinfo(entry, None)})
        except OSError as exc:
            print(f"[Firestorm] Remote access: '{entry}' in remote.allow_from could not be looked up "
                  f"({exc}); it is left out.")
            continue
        networks += [ipaddress.ip_network(a) for a in found]
        allowed.append(f"{entry} ({', '.join(found)})")
    return networks, allowed


def _own_names():
    """(names, addresses) of this machine, for the remote Host check and the certificate.
    Loopback addresses are left out (on macOS the host name resolves to 127.0.0.1 and ::1),
    and so is a reverse-lookup name (macOS's getfqdn can answer 1.0.0...ip6.arpa)."""
    names, addresses = [], []
    host = socket.gethostname().lower()
    for name in (host.split(".")[0], host, socket.getfqdn().lower()):
        if name and name not in names and not name.endswith(".arpa"):
            names.append(name)
    found = []
    for name in names:
        try:
            found += [info[4][0] for info in socket.getaddrinfo(name, None)]
        except OSError:
            pass
    # The address other machines use, which the host name often doesn't resolve to
    # (127.0.1.1 on many Linux installs). Connecting a UDP socket sends nothing.
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))
            found.append(s.getsockname()[0])
    except OSError:
        pass
    for address in found:
        # A Python built without IPv6 (Flame's on macOS) returns IPv6 results as a raw
        # (family, bytes) pair, whose first item ip_address would read as 0.0.0.30.
        if not isinstance(address, str):
            continue
        try:
            ip = ipaddress.ip_address(address)
        except ValueError:      # scoped IPv6 (fe80::1%eth0): no use in a Host header
            continue
        if not ip.is_link_local and not ip.is_loopback and str(ip) not in addresses:
            addresses.append(str(ip))
    return names, addresses


def _make_tls_cert(cert_path: str, key_path: str, names, addresses):
    """Make the remote listener's self-signed certificate with the openssl command, the
    only tool outside the standard library the bridge uses. Kept in this one function so
    another way (macOS's LibreSSL, say) can be added here."""
    san = ",".join([f"DNS:{n}" for n in names] + [f"IP:{a}" for a in addresses])
    cmd = ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-sha256",
           "-days", "825",   # Apple refuses TLS server certificates valid for longer
           "-subj", f"/CN={(names or ['logik-firestorm'])[0][:64]}",
           "-addext", f"subjectAltName={san}", "-addext", "extendedKeyUsage=serverAuth",
           "-keyout", key_path, "-out", cert_path]
    # Flame's library path could load its own libcrypto into the system openssl
    env = {k: v for k, v in os.environ.items() if k not in ("LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH")}
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=60, env=env)
    except FileNotFoundError:
        raise RuntimeError("the openssl command was not found; it is needed once, "
                           "to make the certificate")
    if out.returncode != 0 or not os.path.isfile(cert_path):
        for path in (cert_path, key_path):
            if os.path.exists(path):
                os.remove(path)
        raise RuntimeError(f"openssl could not make the certificate: {out.stderr.strip()[-400:]}")


def _cert_fingerprint(cert_path: str) -> str:
    import ssl
    with open(cert_path) as f:
        digest = hashlib.sha256(ssl.PEM_cert_to_DER_cert(f.read())).hexdigest().upper()
    return ":".join(digest[i:i + 2] for i in range(0, len(digest), 2))


def _start_remote():
    """Open the remote listener if firestorm_config.json enables it. A problem is printed
    and leaves the local listener running. start() runs this in its own thread: looking
    up the machine's names can wait seconds on DNS (getfqdn took 5 s on one workstation),
    and openssl runs on the first start, neither of which may hold up Flame."""
    with _remote_lock:
        _open_remote()


def _open_remote():
    global _remote_server, _remote_token, _remote_hosts, _remote_read_only_off
    if not _server_started:   # stop() came first: don't open a listener nobody will close
        return
    cfg = _site_config().get("remote")
    if not isinstance(cfg, dict) or not cfg.get("enabled") or _remote_server is not None:
        return
    try:
        import ssl
        entries = [str(n).strip() for n in cfg.get("allow_from") or [] if str(n).strip()]
        if not entries:
            print("[Firestorm] Remote access not started: remote.allow_from in firestorm_config.json "
                  "is empty. List the machines, addresses or networks allowed to connect, "
                  "for example [\"workstation01\", \"192.168.10.0/24\"].")
            return
        networks, allowed = _allow_networks(entries)
        if not networks:
            print("[Firestorm] Remote access not started: none of the names in remote.allow_from "
                  "could be looked up, so no machine would be allowed to connect.")
            return
        port = int(cfg.get("port") or REMOTE_PORT_DEFAULT)
        listen = str(cfg.get("listen") or "0.0.0.0")
        names, addresses = _own_names()
        for name in cfg.get("hostnames") or []:
            name = str(name).strip().lower()
            if name and name not in names:
                names.append(name)
        cert_path = os.path.join(TLS_DIR, "cert.pem")
        key_path = os.path.join(TLS_DIR, "key.pem")
        os.makedirs(TLS_DIR, mode=0o700, exist_ok=True)
        os.chmod(TLS_DIR, 0o700)
        if not (os.path.isfile(cert_path) and os.path.isfile(key_path)):
            _make_tls_cert(cert_path, key_path, names, addresses)
        os.chmod(key_path, 0o600)
        os.chmod(cert_path, 0o644)   # Flame's umask 0 would leave openssl's output world-writable
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(cert_path, key_path)
        _remote_token = _load_or_create_secret(REMOTE_TOKEN_PATH)[0]
        _remote_hosts = frozenset(f"[{a}]:{port}" if ":" in a else f"{a}:{port}"
                                  for a in names + addresses)
        _remote_read_only_off = bool(cfg.get("allow_read_only_off"))
        server = _RemoteHTTPServer((listen, port), networks, context)
    except Exception as exc:
        print(f"[Firestorm] Remote access not started: {exc}")
        return
    threading.Thread(target=server.serve_forever, daemon=True, name="LogikFirestormRemote").start()
    _remote_server = server

    # What the user needs on the other machine. Never the token itself: the console
    # may be shown to anyone near the screen.
    host = names[0] if names else "this-machine"
    url = f"https://{host}:{port}"
    folder = f"~/.config/logik_firestorm/remotes/{host}"
    home = os.path.expanduser("~") + os.sep
    # scp takes a path relative to the home folder on the other end
    here = {p: p[len(home):] if p.startswith(home) else p for p in (REMOTE_TOKEN_PATH, cert_path)}
    print(f"[Firestorm] Remote access on {url} for {', '.join(allowed)}")
    print(f"[Firestorm]   certificate SHA-256 {_cert_fingerprint(cert_path)}")
    print(f"[Firestorm]   token: {REMOTE_TOKEN_PATH}   certificate: {cert_path}")
    print("[Firestorm]   To connect an assistant on another machine, run there:")
    print(f"      mkdir -p {folder}")
    print(f"      scp {host}:{here[REMOTE_TOKEN_PATH]} {host}:{here[cert_path]} {folder}/")
    print(f"      chmod 600 {folder}/remote_token")
    print(f"      claude mcp add firestorm-{host} -e FIRESTORM_BRIDGE={url} "
          f"-e FIRESTORM_REMOTE_DIR={folder} -- logik-firestorm")
    print(f"[Firestorm]   Dashboard: {url}/#token=<the contents of remote_token>")


def _stop_remote():
    global _remote_server
    with _remote_lock:
        if _remote_server is not None:
            _remote_server.shutdown()
            _remote_server.server_close()   # its port is fixed, so free it for the next start
            _remote_server = None


# ---------------------------------------------------------------------------
# Start / stop
# ---------------------------------------------------------------------------

def stop():
    global _server_started, _server
    if _server is not None:
        _server.shutdown()
        _server = None
    _server_started = False   # before _stop_remote, so a remote start still running stays shut
    _stop_remote()
    print("[Firestorm] Stopped.")


def start():
    global _server_started, _server, BRIDGE_PORT, _token
    if _server_started:
        print(f"[Firestorm] Already running on port {BRIDGE_PORT} — call firestorm_bridge.stop() first.")
        return
    try:
        note = prepare_config_dir()
        if note:
            print(f"[Firestorm] {note}")
        # Earlier versions kept the frame cache in the settings folder.
        import shutil
        shutil.rmtree(os.path.join(CONFIG_DIR, "thumbs"), ignore_errors=True)
    except Exception as exc:
        print(f"[Firestorm] Could not move the settings folder to {CONFIG_DIR}: {exc}")
    try:
        import flame
        _token = _load_or_create_token()
        BRIDGE_PORT = _find_free_port()
        _server = _ReuseAddrHTTPServer(("127.0.0.1", BRIDGE_PORT), _Handler)
        t = threading.Thread(target=_server.serve_forever, daemon=True, name="LogikFirestorm")
        t.start()
        _server_started = True
        flame.schedule_idle_event(_idle_drain)
        try:
            linked = sync_skills()["linked"]
            if linked:
                print(f"[Firestorm] Linked shared skills: {', '.join(linked)}")
        except Exception as exc:
            print(f"[Firestorm] Could not sync shared skills: {exc}")
        print(f"[Firestorm] Started on http://127.0.0.1:{BRIDGE_PORT} (token: {TOKEN_PATH})")
    except Exception as exc:
        print(f"[Firestorm] ERROR -- could not start: {exc}")
        return
    # Flame's main thread runs this: the remote listener starts beside it, not in its way
    threading.Thread(target=_start_remote, daemon=True, name="LogikFirestormRemoteStart").start()
