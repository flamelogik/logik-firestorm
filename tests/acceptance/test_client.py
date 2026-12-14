"""The MCP server's side: a remote bridge with a pinned certificate, and telling a busy
Flame (takes connections, doesn't answer) from a missing one."""

import os
import shutil
import socket
import threading
import time

import pytest

from conftest import free_port


@pytest.fixture
def server(monkeypatch, tmp_path):
    from mcp_server import server
    for name in ("FIRESTORM_BRIDGE", "FIRESTORM_REMOTE_DIR", "FIRESTORM_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setattr(server, "PROBE_TIMEOUT", 0.3)
    monkeypatch.setattr(server, "_bridge_cache", {"url": None, "expires": 0})
    monkeypatch.setattr(server, "_silent_since", {})
    return server


@pytest.fixture
def silent_port():
    """A port that takes connections and reads what is sent, but never answers: what a
    bridge looks like while Flame's main thread is blocked. Yields (port, received bytes)."""
    received = []
    listener = socket.create_server(("127.0.0.1", 0))
    stop = threading.Event()
    held = []

    def accept():
        listener.settimeout(0.05)
        while not stop.is_set():
            try:
                conn, _ = listener.accept()
            except OSError:
                continue
            held.append(conn)
            conn.settimeout(0.05)
            try:
                received.append(conn.recv(65536))
            except OSError:
                pass

    t = threading.Thread(target=accept, daemon=True)
    t.start()
    yield listener.getsockname()[1], received
    stop.set()
    t.join(1)
    for conn in held:
        conn.close()
    listener.close()


def remote_dir(tmp_path, token_path, cert_path, name="flame01"):
    folder = tmp_path / ".config" / "logik_firestorm" / "remotes" / name
    folder.mkdir(parents=True)
    shutil.copy(token_path, folder / "remote_token")
    shutil.copy(cert_path, folder / "cert.pem")
    return folder


def test_remote_bridge_with_the_pinned_certificate(server, remote, tmp_path, monkeypatch):
    fb, rport, _, cert = remote
    remote_dir(tmp_path, fb.REMOTE_TOKEN_PATH, cert)
    monkeypatch.setenv("FIRESTORM_BRIDGE", f"https://localhost:{rport}")
    monkeypatch.setenv("FIRESTORM_REMOTE_DIR", "~/.config/logik_firestorm/remotes/flame01")   # ~ is expanded
    status = server.flame_status()
    assert status["state"] == "ready" and status["read_only"] is False
    assert status["running"] is None and status["queued"] == 0
    assert server._call("get_version") == {"version": "stand-in"}


def test_remote_bridge_with_another_certificate_is_refused(server, remote, tmp_path, monkeypatch):
    fb, rport, _, _ = remote
    other = tmp_path / "other"
    other.mkdir()
    fb._make_tls_cert(str(other / "cert.pem"), str(other / "key.pem"), ["localhost"], ["127.0.0.1"])
    folder = remote_dir(tmp_path, fb.REMOTE_TOKEN_PATH, str(other / "cert.pem"))
    monkeypatch.setenv("FIRESTORM_BRIDGE", f"https://localhost:{rport}")
    monkeypatch.setenv("FIRESTORM_REMOTE_DIR", str(folder))
    with pytest.raises(server.BridgeError, match="certificate"):
        server._call("get_version")
    with pytest.raises(server.BridgeError, match="certificate"):
        server.flame_status()


def test_remote_bridge_with_the_wrong_token_is_unauthorized(server, remote, bridge, tmp_path, monkeypatch):
    fb, rport, _, cert = remote
    folder = remote_dir(tmp_path, fb.TOKEN_PATH, cert)    # the local token, which remote refuses
    monkeypatch.setenv("FIRESTORM_BRIDGE", f"https://localhost:{rport}")
    monkeypatch.setenv("FIRESTORM_REMOTE_DIR", str(folder))
    status = server.flame_status()
    assert status["state"] == "unauthorized" and "remote_token" in status["message"]
    with pytest.raises(server.BridgeError, match="rejected the token"):
        server._call("get_version")


def test_flame_status_busy_while_silent_down_when_refused(server, silent_port, monkeypatch):
    port, _ = silent_port
    monkeypatch.setenv("FIRESTORM_BRIDGE", f"http://127.0.0.1:{port}")
    first = server.flame_status()
    assert first["state"] == "busy" and first["silent_seconds"] >= 0.3
    time.sleep(0.2)
    second = server.flame_status()
    assert second["state"] == "busy" and second["silent_seconds"] > first["silent_seconds"]
    monkeypatch.setenv("FIRESTORM_BRIDGE", f"http://127.0.0.1:{free_port()}")
    down = server.flame_status()
    assert down["state"] == "down" and "firewall" in down["message"]


def test_local_scan_reports_a_silent_port_as_busy_not_missing(server, silent_port, monkeypatch):
    port, _ = silent_port
    monkeypatch.setattr(server, "BRIDGE_PORT_RANGE", [free_port(), port])
    status = server.flame_status()
    assert status["state"] == "busy" and status["url"] == f"http://127.0.0.1:{port}"
    assert status["read_only"] is False
    monkeypatch.setattr(server, "BRIDGE_PORT_RANGE", [free_port()])
    status = server.flame_status()
    assert status["state"] == "down" and "Cannot find" in status["message"]


@pytest.mark.parametrize("scheme", ["http", "https"])
def test_tool_call_while_busy_fails_at_once_and_sends_nothing(server, silent_port, remote, tmp_path,
                                                             monkeypatch, scheme):
    port, received = silent_port
    if scheme == "https":   # a remote bridge: the TLS handshake itself stalls
        fb, _, _, cert = remote
        monkeypatch.setenv("FIRESTORM_REMOTE_DIR", str(remote_dir(tmp_path, fb.REMOTE_TOKEN_PATH, cert)))
        monkeypatch.setenv("FIRESTORM_BRIDGE", f"https://localhost:{port}")
    else:
        monkeypatch.setenv("FIRESTORM_TOKEN", "not-needed")
        monkeypatch.setenv("FIRESTORM_BRIDGE", f"http://127.0.0.1:{port}")
    t0 = time.time()
    with pytest.raises(server.BridgeError, match="busy") as err:
        server._call("run_python", {"code": "result = 1"})
    assert "Nothing was sent" in str(err.value)
    with pytest.raises(server.BridgeError, match="busy"):
        server._fetch_frame("/stand/in/node")
    assert time.time() - t0 < 3
    assert not any(b"POST" in r or b"run_python" in r or b"/thumb" in r for r in received)
    assert server.flame_status()["state"] == "busy"


def test_a_long_busy_spell_stays_busy_however_often_it_is_asked(server, bridge, monkeypatch):
    # While Flame holds Python, nothing accepts connections either: they wait in the
    # listen queue. With Python's default queue of 5, a few probes (two connections each)
    # filled it, connecting then timed out, and a busy Flame was reported as down.
    fb = bridge[0]
    for cls in (fb._ReuseAddrHTTPServer, fb._RemoteHTTPServer):
        assert cls.request_queue_size >= 128
    listener = fb._ReuseAddrHTTPServer(("127.0.0.1", 0), fb._Handler)   # listens, never accepts
    try:
        monkeypatch.setenv("FIRESTORM_BRIDGE", f"http://127.0.0.1:{listener.server_address[1]}")
        states = [server.flame_status()["state"] for _ in range(12)]
        assert states == ["busy"] * 12
    finally:
        listener.server_close()
