"""Shared set-up for the acceptance tests. They run without Flame: a stand-in
`flame` module lets the bridge start, and every file goes in a temporary folder,
so nothing on the machine running them is touched."""

import json
import os
import socket
import sys
import threading
import types
import urllib.error
import urllib.request

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if REPO not in sys.path:
    sys.path.insert(0, REPO)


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
    fb.TOKEN_PATH = str(home / ".logik_firestorm" / "token")
    fb.READ_ONLY_PATH = str(home / ".logik_firestorm" / "read_only")
    fb.SKILLS_DIR = str(home / ".claude" / "skills")
    fb.SKILLS_BACKUP_DIR = str(home / ".logik_firestorm" / "skills_backup")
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
