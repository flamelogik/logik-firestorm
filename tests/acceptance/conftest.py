"""Shared set-up for the acceptance tests. They run without Flame: a stand-in
`flame` module lets the bridge start, and every file goes in a temporary folder,
so nothing on the machine running them is touched."""

import contextlib
import http.client
import json
import os
import socket
import ssl
import sys
import tempfile
import threading
import time
import types
import urllib.error
import urllib.request

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

# Every test runs with a scratch home folder and no XDG_CONFIG_HOME, set before any test
# imports the bridge or the server, so code that falls back to the defaults (~ and
# ~/.config) can never reach the real settings folder of the user running the tests
os.environ["HOME"] = tempfile.mkdtemp(prefix="firestorm-test-home-")
os.environ.pop("XDG_CONFIG_HOME", None)
os.environ.pop("XDG_CACHE_HOME", None)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def bridge(tmp_path_factory):
    """A running bridge with a stand-in Flame, its token and Read-only files in a
    temporary folder. Yields (module, port, token)."""
    fake = types.ModuleType("flame")
    fake.schedule_idle_event = lambda fn: threading.Timer(0.01, fn).start()
    sys.modules["flame"] = fake
    sys.modules.pop("firestorm_bridge", None)
    import firestorm_bridge as fb

    home = tmp_path_factory.mktemp("home")
    fb.CONFIG_DIR = str(home / ".config" / "logik_firestorm")
    fb.OLD_CONFIG_DIR = str(home / ".logik_firestorm")
    fb.TOKEN_PATH = str(home / ".config" / "logik_firestorm" / "token")
    fb.READ_ONLY_PATH = str(home / ".config" / "logik_firestorm" / "read_only")
    fb.SKILLS_DIR = str(home / ".claude" / "skills")
    fb.SKILLS_BACKUP_DIR = str(home / ".config" / "logik_firestorm" / "skills_backup")
    fb._ACCOUNT_SKILLS_DIR = str(home / ".claude" / "skills" / "synced")
    fb._site_config = lambda: {"read_only_default": False}
    fb._ACTIONS["get_version"] = lambda p: {"version": "stand-in"}
    port = free_port()
    fb._find_free_port = lambda: port
    fb.start()
    with open(fb.TOKEN_PATH) as f:
        token = f.read().strip()
    yield fb, port, token
    fb.stop()


def call(port, path, body=None, token=None, headers=None, method=None):
    """(status, parsed JSON or raw bytes, response headers) for one request."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            status, raw, hdrs = r.status, r.read(), r.headers
    except urllib.error.HTTPError as e:
        status, raw, hdrs = e.code, e.read(), e.headers
    try:
        return status, json.loads(raw), hdrs
    except ValueError:
        return status, raw, hdrs


# ---------------------------------------------------------------------------
# Remote access and a busy Flame
# ---------------------------------------------------------------------------

REMOTE_NAME = "flame01"   # a configured remote.hostnames entry; the tests connect to 127.0.0.1


def remote_settings(port, **changes):
    remote = {"enabled": True, "listen": "127.0.0.1", "port": port,
              "allow_from": ["127.0.0.0/8"], "hostnames": [REMOTE_NAME, "localhost"]}
    remote.update(changes)
    return remote


@pytest.fixture(scope="module")
def remote(bridge, tmp_path_factory):
    """The bridge's remote listener on 127.0.0.1, TLS files and remote token in a
    temporary folder. Yields (module, port, remote token, cert.pem path)."""
    fb = bridge[0]
    home = tmp_path_factory.mktemp("remote_home")
    fb.REMOTE_TOKEN_PATH = str(home / ".config" / "logik_firestorm" / "remote_token")
    fb.TLS_DIR = str(home / ".config" / "logik_firestorm" / "tls")
    port = free_port()
    fb._site_config = lambda: {"read_only_default": False, "remote": remote_settings(port)}
    fb._start_remote()
    assert fb._remote_server is not None
    with open(fb.REMOTE_TOKEN_PATH) as f:
        token = f.read().strip()
    yield fb, port, token, os.path.join(fb.TLS_DIR, "cert.pem")
    fb._stop_remote()


@contextlib.contextmanager
def remote_config(fb, remote_entry):
    """Restart the remote listener with `remote_entry` as the site config's "remote"
    (None: no entry), then put the fixture's listener back."""
    saved = fb._site_config
    fb._stop_remote()
    cfg = {"read_only_default": False}
    if remote_entry is not None:
        cfg["remote"] = remote_entry
    fb._site_config = lambda: cfg
    try:
        fb._start_remote()
        yield
    finally:
        fb._stop_remote()
        fb._site_config = saved
        fb._start_remote()


def tls_context(cert_path):
    """A client context trusting only cert_path, as the MCP server builds it."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.load_verify_locations(cert_path)
    return ctx


def https_call(port, cert_path, path, body=None, token=None, host=REMOTE_NAME, method=None, timeout=10):
    """(status, parsed JSON or raw bytes, response headers) for one request to the
    remote listener on 127.0.0.1, sent with Host: <host>:<port>."""
    conn = http.client.HTTPSConnection("127.0.0.1", port, context=tls_context(cert_path), timeout=timeout)
    try:
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Host": f"{host}:{port}", "Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        conn.request(method or ("POST" if data is not None else "GET"), path, body=data, headers=headers)
        r = conn.getresponse()
        status, raw, hdrs = r.status, r.read(), r.headers
    finally:
        conn.close()
    try:
        return status, json.loads(raw), hdrs
    except ValueError:
        return status, raw, hdrs


@contextlib.contextmanager
def flame_blocked():
    """Stand in for a Flame whose main thread is busy: the bridge's queue drain doesn't
    run until the block ends (the drain already scheduled runs once and reschedules
    itself behind the block)."""
    gate = threading.Event()
    fake = sys.modules["flame"]
    saved = fake.schedule_idle_event

    def blocked(fn):
        threading.Thread(target=lambda: gate.wait() and fn(), daemon=True).start()

    fake.schedule_idle_event = blocked
    time.sleep(0.1)
    try:
        yield
    finally:
        fake.schedule_idle_event = saved
        gate.set()
