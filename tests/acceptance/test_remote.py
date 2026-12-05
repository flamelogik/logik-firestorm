"""Remote access: the bridge's second listener (TLS, allow_from, its own token, Host
check, the Read-only rule), with a stand-in Flame and 127.0.0.1 as the remote machine."""

import http.client
import os
import socket
import ssl
import stat
import time

import pytest

from conftest import (REMOTE_NAME, call, free_port, https_call, remote_config, remote_settings,
                      tls_context)


def test_no_remote_config_means_no_second_listener(remote, capsys):
    fb = remote[0]
    for entry in (None, {}, remote_settings(free_port(), enabled=False)):
        with remote_config(fb, entry):
            capsys.readouterr()
            fb._start_remote()
            assert fb._remote_server is None
            assert "Remote access" not in capsys.readouterr().out


def test_empty_allow_from_or_a_bad_setting_refuses_remote_but_local_works(remote, bridge, capsys):
    fb, rport, _, _ = remote
    _, port, token = bridge
    with remote_config(fb, remote_settings(free_port(), allow_from=[])):
        assert fb._remote_server is None
        assert "remote.allow_from" in capsys.readouterr().out
        assert call(port, "/status")[0] == 200
        assert call(port, "/execute", {"action": "get_version"}, token=token)[0] == 200
    with remote_config(fb, remote_settings(free_port(), allow_from=["10.0.0.0/99"])):
        assert fb._remote_server is None
        assert "Remote access not started" in capsys.readouterr().out
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        with remote_config(fb, remote_settings(taken.getsockname()[1])):
            assert fb._remote_server is None
            assert "Remote access not started" in capsys.readouterr().out
            assert call(port, "/status")[0] == 200


def test_remote_listener_speaks_tls_only(remote):
    _, rport, token, cert = remote
    conn = http.client.HTTPConnection("127.0.0.1", rport, timeout=5)
    with pytest.raises((OSError, http.client.HTTPException)):
        conn.request("GET", "/status", headers={"Host": f"{REMOTE_NAME}:{rport}"})
        conn.getresponse()
    conn.close()
    assert https_call(rport, cert, "/status")[0] == 200


def test_remote_files_are_private(remote):
    fb, _, _, cert = remote
    assert stat.S_IMODE(os.stat(fb.REMOTE_TOKEN_PATH).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(os.path.join(fb.TLS_DIR, "key.pem")).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(fb.TLS_DIR).st_mode) == 0o700


def test_client_outside_allow_from_is_refused(remote):
    fb, _, token, cert = remote
    port = free_port()
    with remote_config(fb, remote_settings(port, allow_from=["192.0.2.0/24"])):
        assert fb._remote_server is not None
        with pytest.raises(OSError):
            https_call(port, cert, "/status", token=token)


def test_allow_from_takes_machine_names_as_well_as_addresses(remote, capsys):
    fb, _, token, cert = remote
    port = free_port()
    with remote_config(fb, remote_settings(port, allow_from=["localhost"])):
        assert fb._remote_server is not None
        assert "localhost (" in capsys.readouterr().out          # the console shows what it resolved to
        assert https_call(port, cert, "/status")[0] == 200
    # A name that can't be looked up is left out (allowing less), the rest still applies
    port = free_port()
    with remote_config(fb, remote_settings(port, allow_from=["no-such-host.invalid", "192.0.2.0/24"])):
        assert fb._remote_server is not None
        assert "could not be looked up" in capsys.readouterr().out
        with pytest.raises(OSError):
            https_call(port, cert, "/status", token=token)
    # Only names that can't be looked up: nobody would be allowed, so it doesn't start
    with remote_config(fb, remote_settings(free_port(), allow_from=["no-such-host.invalid"])):
        assert fb._remote_server is None
        assert "Remote access not started" in capsys.readouterr().out


def test_remote_refuses_cross_origin_requests(remote):
    _, rport, rtoken, cert = remote
    status, _, hdrs = https_call(rport, cert, "/execute", {"action": "get_version"}, token=rtoken,
                                 method="OPTIONS")
    assert status == 403
    assert "Access-Control-Allow-Origin" not in hdrs
    status, _, hdrs = https_call(rport, cert, "/execute", {"action": "get_version"}, token=rtoken)
    assert status == 200 and "Access-Control-Allow-Origin" not in hdrs
    # A page elsewhere can't add the token (that needs a preflight), and no cookie carries it
    status, _, hdrs = https_call(rport, cert, "/execute", {"action": "run_python",
                                                          "params": {"code": "result = 1"}})
    assert status == 401 and "Access-Control-Allow-Origin" not in hdrs


def test_each_listener_accepts_only_its_own_token(remote, bridge):
    _, rport, rtoken, cert = remote
    _, port, token = bridge
    assert rtoken != token
    assert https_call(rport, cert, "/execute", {"action": "get_version"}, token=token)[0] == 401
    assert https_call(rport, cert, "/execute", {"action": "get_version"})[0] == 401
    status, body, _ = https_call(rport, cert, "/execute", {"action": "get_version"}, token=rtoken)
    assert status == 200 and body["result"] == {"version": "stand-in"}
    assert call(port, "/execute", {"action": "get_version"}, token=rtoken)[0] == 401


def test_remote_answers_only_to_its_own_names(remote):
    _, rport, rtoken, cert = remote
    assert https_call(rport, cert, "/status", host="evil.example")[0] == 403
    assert https_call(rport, cert, "/execute", {"action": "get_version"}, token=rtoken,
                      host="evil.example")[0] == 403
    assert https_call(rport, cert, "/status", host="127.0.0.1")[0] == 403    # not one of its addresses
    assert https_call(rport, cert, "/status", host=REMOTE_NAME)[0] == 200    # remote.hostnames
    assert https_call(rport, cert, "/status", host=socket.gethostname().lower())[0] == 200
    conn = http.client.HTTPSConnection("127.0.0.1", rport, context=ssl._create_unverified_context(), timeout=5)
    conn.request("GET", "/status", headers={"Host": f"{REMOTE_NAME}:1234"})  # wrong port
    assert conn.getresponse().status == 403
    conn.close()


def test_remote_read_only_can_go_on_but_off_only_when_the_site_allows(remote, bridge):
    fb, rport, rtoken, cert = remote
    _, port, token = bridge
    try:
        status, body, _ = https_call(rport, cert, "/read_only", {"enabled": True}, token=rtoken)
        assert status == 200 and body["read_only"] is True
        status, body, _ = https_call(rport, cert, "/read_only", {"enabled": False}, token=rtoken)
        assert status == 403 and "workstation" in body["error"]
        assert fb.read_only() is True
        # the local listener is unchanged
        assert call(port, "/read_only", {"enabled": False}, token=token)[0] == 200
        assert fb.read_only() is False
        with remote_config(fb, remote_settings(rport, allow_read_only_off=True)):
            fb.set_read_only(True)
            status, body, _ = https_call(rport, cert, "/read_only", {"enabled": False}, token=rtoken)
            assert status == 200 and body["read_only"] is False
    finally:
        fb.set_read_only(False)


def test_dashboard_works_over_remote_and_the_log_names_the_client(remote):
    _, rport, rtoken, cert = remote
    status, page, hdrs = https_call(rport, cert, "/")
    assert status == 200 and b"<html" in page.lower() and hdrs["Content-Type"].startswith("text/html")
    status, js, _ = https_call(rport, cert, "/static/dashboard.js")
    assert status == 200 and b"bridgeToken" in js
    assert https_call(rport, cert, "/execute", {"action": "get_version"}, token=rtoken)[0] == 200
    status, body, _ = https_call(rport, cert, "/log", token=rtoken)
    assert status == 200 and body["log"][-1]["action"] == "get_version"
    assert body["log"][-1]["client"] == "127.0.0.1"


def test_stalled_tls_handshake_does_not_block_others(remote, monkeypatch):
    fb, rport, rtoken, cert = remote
    monkeypatch.setattr(fb, "_REMOTE_TIMEOUT", 0.5)
    stalled = socket.create_connection(("127.0.0.1", rport), timeout=5)
    try:
        time.sleep(0.1)
        t0 = time.time()
        assert https_call(rport, cert, "/execute", {"action": "get_version"}, token=rtoken)[0] == 200
        assert time.time() - t0 < 0.5
        # and the stalled client is dropped once its time is up
        try:
            assert stalled.recv(1) == b""
        except ConnectionResetError:
            pass
    finally:
        stalled.close()


def test_certificate_names_this_machine_and_the_configured_hosts(remote):
    fb, rport, _, cert = remote
    with socket.create_connection(("127.0.0.1", rport), timeout=5) as raw:
        with tls_context(cert).wrap_socket(raw) as tls:
            names = {v for k, v in tls.getpeercert()["subjectAltName"] if k == "DNS"}
    assert REMOTE_NAME in names and socket.gethostname().lower() in names
    assert len(fb._cert_fingerprint(cert).split(":")) == 32


def test_a_slow_remote_start_does_not_hold_up_the_bridge(remote, bridge, monkeypatch):
    # On one workstation socket.getfqdn() took 5 s (a reverse lookup timing out); start()
    # runs on Flame's main thread, so the remote side must start beside it, not in its way
    fb, rport, _, cert = remote
    _, port, token = bridge
    slow_names = fb._own_names

    def own_names():
        time.sleep(1.5)
        return slow_names()

    monkeypatch.setattr(fb, "_own_names", own_names)
    local = fb._server
    fb.stop()
    local.server_close()            # free the local port so start() can take it again
    t0 = time.time()
    fb.start()
    assert time.time() - t0 < 1.0
    assert call(port, "/execute", {"action": "get_version"}, token=token)[0] == 200
    deadline = time.time() + 10
    while fb._remote_server is None and time.time() < deadline:
        time.sleep(0.1)
    assert fb._remote_server is not None
    assert https_call(rport, cert, "/status")[0] == 200


def test_a_remote_start_after_stop_opens_nothing(remote):
    fb = remote[0]
    fb._stop_remote()
    fb._server_started = False      # as stop() leaves it, while a remote start is still on its way
    try:
        fb._start_remote()
        assert fb._remote_server is None
    finally:
        fb._server_started = True
        fb._start_remote()
    assert fb._remote_server is not None


def test_a_refused_address_is_reported_once(remote, capsys):
    fb, _, token, cert = remote
    port = free_port()
    with remote_config(fb, remote_settings(port, allow_from=["192.0.2.0/24"])):
        capsys.readouterr()
        for _ in range(3):
            with pytest.raises(OSError):
                https_call(port, cert, "/status", token=token)
        time.sleep(0.2)
        out = capsys.readouterr().out
    assert out.count("refused 127.0.0.1 (not in remote.allow_from)") == 1


def test_files_stay_private_under_flames_umask(remote, tmp_path, monkeypatch):
    # Flame runs with umask 0: anything not given a mode would be world-writable
    fb = remote[0]
    monkeypatch.setattr(fb, "TLS_DIR", str(tmp_path / "tls"))
    monkeypatch.setattr(fb, "READ_ONLY_PATH", str(tmp_path / "read_only"))
    mode = lambda p: stat.S_IMODE(os.stat(p).st_mode)
    old = os.umask(0)
    try:
        fb.set_read_only(True)
        assert mode(tmp_path / "read_only") == 0o600
        with remote_config(fb, remote_settings(free_port())):
            assert fb._remote_server is not None
    finally:
        os.umask(old)
        fb.set_read_only(False)
    assert mode(tmp_path / "tls" / "cert.pem") == 0o644
    assert mode(tmp_path / "tls" / "key.pem") == 0o600
    assert mode(tmp_path / "tls") == 0o700


def test_own_names_leave_out_loopback_and_reverse_lookup_names(remote, monkeypatch):
    """As macOS answers: the host name resolves to loopback too, and getfqdn to ::1's
    reverse-lookup name. Neither belongs in the Host check or the certificate."""
    fb = remote[0]
    monkeypatch.setattr(socket, "gethostname", lambda: "Studio-Mac.local")
    monkeypatch.setattr(socket, "getfqdn", lambda *a: "1.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0.ip6.arpa")
    found = {"studio-mac.local": ["127.0.0.1", "192.0.2.10", "::1", "fe80::1"]}

    def getaddrinfo(name, *a, **k):
        if name not in found:
            raise socket.gaierror(8, "nodename nor servname provided, or not known")
        return [(None, None, None, "", (a, 0)) for a in found[name]]
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    names, addresses = fb._own_names()
    assert names == ["studio-mac", "studio-mac.local"]
    assert "127.0.0.1" not in addresses and "::1" not in addresses and "fe80::1" not in addresses
    assert "192.0.2.10" in addresses


def test_own_names_skip_raw_ipv6_results(remote, monkeypatch):
    """Flame's Python on macOS is built without IPv6: getaddrinfo then gives IPv6 results
    as (30, b'...'), and ip_address(30) would put 0.0.0.30 in the certificate."""
    fb = remote[0]
    monkeypatch.setattr(socket, "gethostname", lambda: "studio-mac.local")
    monkeypatch.setattr(socket, "getfqdn", lambda *a: "studio-mac.local")
    monkeypatch.setattr(socket, "getaddrinfo", lambda name, *a, **k: [
        (socket.AF_INET6, None, None, "", (30, b"\x00" * 24)),
        (socket.AF_INET, None, None, "", ("192.0.2.10", 0))])
    addresses = fb._own_names()[1]
    assert "192.0.2.10" in addresses and "0.0.0.30" not in addresses
